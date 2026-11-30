from datetime import datetime, timedelta

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from .day_planning import OPTIMIZED, day_plans, snapshot_cases
from .models import (AuditEvent, Case, PolicyVersion, SimulationComparison, SimulationItem,
                     SimulationRun, WorkItem, WorkQueue)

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
def update_item(item, actor, action, actual_minutes=None, reason=""):
    case = Case.objects.select_for_update().get(pk=item.case_id)
    item.refresh_from_db()
    if case.status != Case.Status.OPEN or item.status not in ACTIVE:
        raise QueueConflict("This work item is no longer active.")
    if item.assignee_id is not None and item.assignee_id != actor.pk:
        raise QueueConflict("Another operator is working on this case.")

    if action == "claim" and item.status == WorkItem.Status.QUEUED:
        item.assignee = actor
        item.status = WorkItem.Status.IN_PROGRESS
    elif action == "release" and item.status == WorkItem.Status.IN_PROGRESS:
        item.assignee = None
        item.status = WorkItem.Status.QUEUED
    elif action == "defer":
        item.status = WorkItem.Status.DEFERRED
        item.defer_reason = reason
    elif action == "complete" and item.status == WorkItem.Status.IN_PROGRESS:
        item.status = WorkItem.Status.COMPLETED
        item.actual_minutes = actual_minutes
        item.completed_at = timezone.now()
        case.status = Case.Status.CLOSED
        case.save(update_fields=["status"])
    else:
        raise QueueConflict("Refresh the queue before changing this work item.")

    item.save(update_fields=["status", "assignee", "actual_minutes", "completed_at", "defer_reason"])
    AuditEvent.objects.create(actor=actor, action=f"{action}_work_item", entity_id=item.pk)
    return item
