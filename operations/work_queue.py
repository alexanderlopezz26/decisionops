from datetime import datetime, timedelta

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from .day_planning import OPTIMIZED, day_plans, snapshot_cases
from .models import (AuditEvent, Case, PolicyVersion, Resource, SimulationComparison, SimulationItem,
                     SimulationRun, WorkItem, WorkItemLog, WorkQueue)

ACTIVE = (WorkItem.Status.QUEUED, WorkItem.Status.IN_PROGRESS)
CAPACITY_LOCK = 0x444F5053  # DecisionOps shared pool, scoped to this PostgreSQL database.


class QueueConflict(Exception):
    pass


def _lock_shared_capacity():
    # Different comparisons can overlap without locking any of the same case rows.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CAPACITY_LOCK])


def capacity_reservations(start, end):
    # A case lasting at most 24 hours cannot overlap if its planned finish is any later.
    return Q(plan__completed_at__gt=start, plan__completed_at__lt=end + timedelta(days=1)) & ~Q(
        status=WorkItem.Status.DEFERRED,
    )


def _check_shared_capacity(items):
    windows = sorted((item.plan.completed_at - timedelta(minutes=item.planned_minutes), item.plan.completed_at)
                     for item in items)
    earliest = windows[0][0]
    latest = max(end for _, end in windows)
    reserved = WorkItem.objects.filter(capacity_reservations(earliest, latest)).values_list(
        "plan__completed_at", "planned_minutes", "queue_id",
    )
    previous = iter(sorted((end - timedelta(minutes=minutes), end, queue_id)
                           for end, minutes, queue_id in reserved))
    occupied = next(previous, None)
    for start, end in windows:
        # Consecutive slots can share a boundary without using the same minute.
        while occupied and occupied[1] <= start:
            occupied = next(previous, None)
        if occupied and occupied[0] < end:
            raise QueueConflict(f"This plan overlaps shared capacity in queue {occupied[2]}. "
                                "Review a different time or defer conflicting work that is still active.")


@transaction.atomic
def publish_day(run, day, actor, *, require_current=False):
    # Serialize policy selection for the comparison before reserving its cases.
    comparison = SimulationComparison.objects.select_for_update().only("id", "input_snapshot", "as_of").get(pk=run.comparison_id)
    existing = WorkQueue.objects.filter(comparison_id=run.comparison_id, day=day).first()
    if existing:
        if existing.policy_id != run.policy_id:
            raise QueueConflict("This day was already published using another policy.")
        return existing

    _lock_shared_capacity()
    plans = list(run.items.filter(day=day, completed_at__isnull=False).only("id", "external_id", "completed_at"))
    cases = {case.external_id: case for case in Case.objects.select_for_update().filter(
        external_id__in=[plan.external_id for plan in plans], status=Case.Status.OPEN,
    ).order_by("pk")}
    reserved = set(WorkItem.objects.filter(case_id__in=[case.pk for case in cases.values()], status__in=ACTIVE)
                   .values_list("case_id", flat=True))
    available = [(plan, cases[plan.external_id]) for plan in plans
                 if plan.external_id in cases and cases[plan.external_id].pk not in reserved]
    if require_current:
        start = max(timezone.now(), comparison.as_of)
        for planned, case in available:
            snapshot = comparison.input_snapshot[case.external_id]
            if (case.estimated_effort_minutes != snapshot["estimated_effort_minutes"]
                    or case.impact != snapshot["impact"]
                    or case.due_at != datetime.fromisoformat(snapshot["due_at"])
                    or case.created_at != datetime.fromisoformat(snapshot["created_at"])
                    or case.category != snapshot["category"]
                    or (run.policy.name == "protect-deadlines"
                        and start + (planned.completed_at - comparison.as_of) > case.due_at)):
                raise QueueConflict("The optimized plan is stale. Create and review a new simulation.")
        if len(available) != len(plans):
            raise QueueConflict("A selected case is closed or reserved. Create and review a new simulation.")
    if not available:
        raise QueueConflict("This day has no available open cases to publish.")

    items = []
    for plan, case in available:
        snapshot = comparison.input_snapshot[plan.external_id]
        items.append(WorkItem(plan=plan, case=case,
                              planned_minutes=snapshot["estimated_effort_minutes"],
                              planned_due_at=datetime.fromisoformat(snapshot["due_at"])))
    _check_shared_capacity(items)
    queue = WorkQueue.objects.create(comparison_id=run.comparison_id, policy_id=run.policy_id,
                                     day=day, excluded_count=len(plans) - len(available))
    for item in items:
        item.queue = queue
    WorkItem.objects.bulk_create(items)
    AuditEvent.objects.create(actor=actor, action="publish_queue", entity_id=queue.pk)
    return queue


@transaction.atomic
def publish_optimized(comparison_id, objective, actor):
    if objective not in OPTIMIZED:
        raise ValueError("Select a supported objective.")
    comparison = SimulationComparison.objects.select_for_update().get(pk=comparison_id)
    existing = WorkQueue.objects.select_related("policy").filter(comparison=comparison, day=1).first()
    if existing:
        if existing.policy.name != objective:
            raise QueueConflict("Day 1 was already published using another policy.")
        return existing
    plans = day_plans(snapshot_cases(comparison.input_snapshot), comparison.as_of, comparison.daily_capacity)
    plan = next(result for result in plans if result.key == objective)
    if not plan.selected:
        raise QueueConflict("The selected objective has no feasible cases to publish.")
    policy, _ = PolicyVersion.objects.get_or_create(name=objective, version=1, defaults={"weights": {}})
    run = SimulationRun.objects.create(comparison=comparison, policy=policy, daily_minutes=[plan.minutes],
                                       metrics={"processed": len(plan.selected), "on_time": plan.on_time,
                                                "processed_impact": plan.impact}, elapsed_ms=0)
    SimulationItem.objects.bulk_create([
        SimulationItem(run=run, rank=index, external_id=item.ranked.case.external_id,
                       day=1, completed_at=item.completed_at)
        for index, item in enumerate(plan.selected, start=1)
    ])
    return publish_day(run, 1, actor, require_current=True)


@transaction.atomic
def update_item(item, actor, action, actual_minutes=None, reason="", breach_reason=""):
    case = Case.objects.select_for_update().get(pk=item.case_id)
    item.refresh_from_db()
    if case.status != Case.Status.OPEN or item.status not in ACTIVE:
        raise QueueConflict("This work item is no longer active.")
    if item.assignee_id is not None and item.assignee_id != actor.pk:
        raise QueueConflict("Another operator is working on this case.")

    update_fields = ["status", "assignee", "actual_minutes", "completed_at", "defer_reason"]
    log_msg = ""
    log_type = WorkItemLog.EntryType.STATUS_CHANGE
    log_severity = WorkItemLog.Severity.INFO

    if action == "claim" and item.status == WorkItem.Status.QUEUED:
        item.assignee = actor
        item.status = WorkItem.Status.IN_PROGRESS
        if item.started_at is None:
            item.started_at = timezone.now()
            update_fields.append("started_at")
        log_msg = f"Taken by {actor.get_username()}."
    elif action == "release" and item.status == WorkItem.Status.IN_PROGRESS:
        item.assignee = None
        item.status = WorkItem.Status.QUEUED
        log_msg = f"Returned to queue by {actor.get_username()}."
    elif action == "defer":
        item.status = WorkItem.Status.DEFERRED
        item.defer_reason = reason
        log_type = WorkItemLog.EntryType.DEVIATION
        log_severity = WorkItemLog.Severity.WARNING
        log_msg = f"Deferred: {reason}"
    elif action == "complete" and item.status == WorkItem.Status.IN_PROGRESS:
        item.status = WorkItem.Status.COMPLETED
        item.actual_minutes = actual_minutes
        item.completed_at = timezone.now()
        if breach_reason:
            item.breach_reason = breach_reason
            update_fields.append("breach_reason")
        case.status = Case.Status.CLOSED
        case.save(update_fields=["status"])
        is_late = item.completed_at > item.planned_due_at
        log_type = WorkItemLog.EntryType.DEVIATION if is_late else WorkItemLog.EntryType.STATUS_CHANGE
        log_severity = WorkItemLog.Severity.WARNING if is_late else WorkItemLog.Severity.INFO
        log_msg = f"Completed in {actual_minutes} min (planned {item.planned_minutes} min)."
        if breach_reason:
            log_msg += f" Breach reason: {breach_reason}."
    else:
        raise QueueConflict("Refresh the queue before changing this work item.")

    item.save(update_fields=update_fields)
    if log_msg:
        WorkItemLog.objects.create(
            work_item=item,
            entry_type=log_type,
            severity=log_severity,
            author=actor,
            message=log_msg,
            metadata={"action": action, "actual_minutes": actual_minutes, "breach_reason": breach_reason},
        )
    AuditEvent.objects.create(actor=actor, action=f"{action}_work_item", entity_id=item.pk)
    return item


@transaction.atomic
def reassign_work_item(item, actor, *, target_user=None, target_resource=None, reason=""):
    """Reassign a queued or in-progress work item to another operator and/or planning resource."""
    case = Case.objects.select_for_update().get(pk=item.case_id)
    item.refresh_from_db()
    if case.status != Case.Status.OPEN or item.status not in ACTIVE:
        raise QueueConflict("Only active or queued work items can be reassigned.")
    if target_user is None and target_resource is None:
        raise ValueError("Select a target operator or resource for reassignment.")

    prev_user = item.assignee.get_username() if item.assignee_id else "unassigned"
    prev_res = item.assigned_resource.code if item.assigned_resource_id else "unassigned"
    update_fields = ["reassignment_count"]

    if target_user is not None:
        item.assignee = target_user
        if item.status == WorkItem.Status.QUEUED:
            item.status = WorkItem.Status.IN_PROGRESS
            update_fields.append("status")
            if item.started_at is None:
                item.started_at = timezone.now()
                update_fields.append("started_at")
        update_fields.append("assignee")

    if target_resource is not None:
        item.assigned_resource = target_resource
        update_fields.append("assigned_resource")
        case.assigned_resource = target_resource
        case.save(update_fields=["assigned_resource"])

    item.reassignment_count += 1
    item.save(update_fields=update_fields)

    new_user = item.assignee.get_username() if item.assignee_id else "unassigned"
    new_res = item.assigned_resource.code if item.assigned_resource_id else "unassigned"
    msg = f"Reassigned operator {prev_user} -> {new_user}; resource {prev_res} -> {new_res}."
    if reason:
        msg += f" Reason: {reason}"
    WorkItemLog.objects.create(
        work_item=item,
        entry_type=WorkItemLog.EntryType.REASSIGNMENT,
        severity=WorkItemLog.Severity.INFO,
        author=actor,
        message=msg,
        metadata={"from_user": prev_user, "to_user": new_user, "from_resource": prev_res, "to_resource": new_res},
    )
    AuditEvent.objects.create(actor=actor, action="reassign_work_item", entity_id=item.pk)
    return item


@transaction.atomic
def add_work_item_log(item, actor, *, entry_type="comment", severity="info", message="", metadata=None):
    """Record a comment or operational incident on a work item."""
    cleaned = (message or "").strip()
    if not cleaned:
        raise ValueError("Log message cannot be empty.")
    if entry_type not in WorkItemLog.EntryType.values:
        raise ValueError("Unsupported log entry type.")
    if severity not in WorkItemLog.Severity.values:
        raise ValueError("Unsupported severity level.")
    entry = WorkItemLog.objects.create(
        work_item=item,
        entry_type=entry_type,
        severity=severity,
        author=actor,
        message=cleaned[:1500],
        metadata=metadata or {},
    )
    AuditEvent.objects.create(actor=actor, action=f"log_{entry_type}", entity_id=item.pk)
    return entry


@transaction.atomic
def approve_work_queue(queue, actor, notes=""):
    """Explicitly approve a work queue and record governance metadata."""
    queue.approval_status = WorkQueue.ApprovalStatus.APPROVED
    queue.approved_by = actor
    queue.approved_at = timezone.now()
    queue.approval_notes = (notes or "").strip()[:300]
    queue.save(update_fields=["approval_status", "approved_by", "approved_at", "approval_notes"])
    AuditEvent.objects.create(actor=actor, action="approve_queue", entity_id=queue.pk)
    return queue


@transaction.atomic
def publish_resource_plan(comparison_id, resource_plan, actor, *, approval_notes="", approve=True):
    """Publish a ResourcePlanResult into an auditable WorkQueue with resource assignments."""
    if not resource_plan.assignments:
        raise QueueConflict("The resource plan has no scheduled cases to publish.")
    comparison = SimulationComparison.objects.select_for_update().get(pk=comparison_id)
    existing = WorkQueue.objects.select_related("policy").filter(comparison=comparison, day=1).first()
    if existing:
        if existing.policy.name != f"res_{resource_plan.solver}"[:30]:
            raise QueueConflict("Day 1 was already published using another policy.")
        return existing

    policy_name = f"res_{resource_plan.solver}"[:30]
    policy, _ = PolicyVersion.objects.get_or_create(name=policy_name, version=1, defaults={"weights": {}})
    run = SimulationRun.objects.create(
        comparison=comparison,
        policy=policy,
        daily_minutes=[resource_plan.metrics["total_minutes"]],
        metrics=resource_plan.metrics,
        elapsed_ms=resource_plan.elapsed_ms,
    )
    sim_items = SimulationItem.objects.bulk_create([
        SimulationItem(
            run=run,
            rank=idx,
            external_id=a.task.external_id,
            score=a.soft_score,
            contributions={"resource": a.resource_code, "start_minute": a.start_minute, "end_minute": a.end_minute},
            day=1,
            completed_at=a.completed_at,
        )
        for idx, a in enumerate(resource_plan.assignments, start=1)
    ])

    _lock_shared_capacity()
    cases = {
        case.external_id: case
        for case in Case.objects.select_for_update()
        .filter(external_id__in=[a.task.external_id for a in resource_plan.assignments], status=Case.Status.OPEN)
        .order_by("pk")
    }
    reserved = set(
        WorkItem.objects.filter(case_id__in=[c.pk for c in cases.values()], status__in=ACTIVE)
        .values_list("case_id", flat=True)
    )
    res_models = {r.code: r for r in Resource.objects.filter(code__in=[a.resource_code for a in resource_plan.assignments])}

    items = []
    for sim_item, a in zip(sim_items, resource_plan.assignments):
        case = cases.get(a.task.external_id)
        if case is None or case.pk in reserved:
            continue
        items.append(
            WorkItem(
                plan=sim_item,
                case=case,
                planned_minutes=a.task.effort,
                planned_due_at=a.task.due_at,
                planned_start_at=a.start_at,
                assigned_resource=res_models.get(a.resource_code),
            )
        )
    if not items:
        raise QueueConflict("No available open cases remain to publish from this resource plan.")

    queue = WorkQueue.objects.create(
        comparison=comparison,
        policy=policy,
        day=1,
        excluded_count=len(resource_plan.assignments) - len(items),
        approval_status=WorkQueue.ApprovalStatus.APPROVED if approve else WorkQueue.ApprovalStatus.DRAFT,
        approved_by=actor if approve else None,
        approved_at=timezone.now() if approve else None,
        approval_notes=(approval_notes or "").strip()[:300],
        plan_snapshot={
            "solver": resource_plan.solver,
            "strict_sla": resource_plan.strict_sla,
            "metrics": resource_plan.metrics,
            "per_resource": resource_plan.per_resource,
            "conflict_count": len(resource_plan.conflicts),
        },
    )
    for item in items:
        item.queue = queue
    WorkItem.objects.bulk_create(items)
    AuditEvent.objects.create(actor=actor, action="publish_resource_plan", entity_id=queue.pk)
    return queue


def queue_execution_analytics(queue) -> dict:
    """Compare planned schedule vs real operational execution for a WorkQueue."""
    items = list(
        queue.items.select_related("case", "assignee", "assigned_resource", "plan")
        .prefetch_related("logs")
        .order_by("plan__completed_at", "plan__rank", "pk")
    )
    total = len(items)
    completed = [i for i in items if i.status == WorkItem.Status.COMPLETED]
    deferred = [i for i in items if i.status == WorkItem.Status.DEFERRED]
    on_time = [i for i in completed if i.completed_at and i.completed_at <= i.planned_due_at]
    late = [i for i in completed if i.completed_at and i.completed_at > i.planned_due_at]

    planned_total_min = sum(i.planned_minutes for i in items)
    planned_completed_min = sum(i.planned_minutes for i in completed)
    actual_completed_min = sum(i.actual_minutes or 0 for i in completed)
    effort_variance_min = actual_completed_min - planned_completed_min
    effort_variance_pct = (
        round(100.0 * effort_variance_min / planned_completed_min, 1) if planned_completed_min else 0.0
    )

    breach_reasons: dict[str, int] = {}
    incident_count = 0
    comment_count = 0
    reassignments = 0
    cumulative_load: dict[str, dict] = {}

    for item in items:
        reassignments += item.reassignment_count
        if item.breach_reason:
            breach_reasons[item.breach_reason] = breach_reasons.get(item.breach_reason, 0) + 1
        for log in item.logs.all():
            if log.entry_type == WorkItemLog.EntryType.INCIDENT:
                incident_count += 1
            elif log.entry_type == WorkItemLog.EntryType.COMMENT:
                comment_count += 1

        owner_key = (
            item.assigned_resource.code if item.assigned_resource_id
            else (item.assignee.get_username() if item.assignee_id else "Unassigned")
        )
        bucket = cumulative_load.setdefault(
            owner_key,
            {"owner": owner_key, "planned_minutes": 0, "actual_minutes": 0, "cases": 0, "completed": 0, "on_time": 0},
        )
        bucket["planned_minutes"] += item.planned_minutes
        bucket["cases"] += 1
        if item.status == WorkItem.Status.COMPLETED:
            bucket["completed"] += 1
            bucket["actual_minutes"] += item.actual_minutes or 0
            if item.completed_at and item.completed_at <= item.planned_due_at:
                bucket["on_time"] += 1

    churn = len(deferred) + reassignments
    plan_stability_pct = round(max(0.0, 100.0 * (1.0 - churn / max(1, total))), 1)
    planned_sla_pct = None
    if queue.plan_snapshot and isinstance(queue.plan_snapshot.get("metrics"), dict):
        planned_sla_pct = queue.plan_snapshot["metrics"].get("sla_met_pct")
    actual_sla_pct = round(100.0 * len(on_time) / len(completed), 1) if completed else None
    resolution_samples = []
    wait_samples = []
    for item in completed:
        if item.actual_minutes:
            resolution_samples.append(float(item.actual_minutes))
        elif item.completed_at and item.started_at:
            resolution_samples.append(max(1.0, (item.completed_at - item.started_at).total_seconds() / 60.0))
        if item.started_at and item.case.created_at and item.started_at >= item.case.created_at:
            wait_samples.append((item.started_at - item.case.created_at).total_seconds() / 60.0)
    mean_resolution = round(sum(resolution_samples) / len(resolution_samples), 1) if resolution_samples else None
    mean_wait = round(sum(wait_samples) / len(wait_samples), 1) if wait_samples else None

    return {
        "total_items": total,
        "completed_items": len(completed),
        "deferred_items": len(deferred),
        "on_time_items": len(on_time),
        "late_items": len(late),
        "completion_rate_pct": round(100.0 * len(completed) / total, 1) if total else 0.0,
        "planned_sla_pct": planned_sla_pct,
        "actual_sla_pct": actual_sla_pct,
        "mean_resolution_minutes": mean_resolution,
        "mean_wait_minutes": mean_wait,
        "planned_total_minutes": planned_total_min,
        "planned_completed_minutes": planned_completed_min,
        "actual_completed_minutes": actual_completed_min,
        "effort_variance_minutes": effort_variance_min,
        "effort_variance_pct": effort_variance_pct,
        "reassignments": reassignments,
        "incident_count": incident_count,
        "comment_count": comment_count,
        "plan_stability_pct": plan_stability_pct,
        "breach_reasons": breach_reasons,
        "cumulative_load": sorted(cumulative_load.values(), key=lambda r: (-r["planned_minutes"], r["owner"])),
    }


def workspace_execution_kpis() -> dict:
    """Aggregate operational execution KPIs across all published work queues."""
    items = list(WorkItem.objects.select_related("case").all())
    total = len(items)
    completed = [i for i in items if i.status == WorkItem.Status.COMPLETED]
    deferred = [i for i in items if i.status == WorkItem.Status.DEFERRED]
    on_time = [i for i in completed if i.completed_at and i.completed_at <= i.planned_due_at]
    planned_comp = sum(i.planned_minutes for i in completed)
    actual_comp = sum(i.actual_minutes or 0 for i in completed)
    reassignments = sum(i.reassignment_count for i in items)
    incidents = WorkItemLog.objects.filter(entry_type=WorkItemLog.EntryType.INCIDENT).count()
    res_samples = [float(i.actual_minutes) for i in completed if i.actual_minutes]
    return {
        "open_backlog": Case.objects.filter(status=Case.Status.OPEN).count(),
        "total_queues": WorkQueue.objects.count(),
        "total_items": total,
        "completed_items": len(completed),
        "sla_met_pct": round(100.0 * len(on_time) / len(completed), 1) if completed else None,
        "mean_resolution_minutes": round(sum(res_samples) / len(res_samples), 1) if res_samples else None,
        "effort_variance_pct": round(100.0 * (actual_comp - planned_comp) / planned_comp, 1) if planned_comp else 0.0,
        "incident_count": incidents,
        "reassignments": reassignments,
        "plan_stability_pct": round(max(0.0, 100.0 * (1.0 - (len(deferred) + reassignments) / max(1, total))), 1) if total else 100.0,
    }
