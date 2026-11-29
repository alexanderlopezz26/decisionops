from datetime import datetime

from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, Case, SimulationComparison, WorkItem, WorkQueue

ACTIVE = (WorkItem.Status.QUEUED, WorkItem.Status.IN_PROGRESS)


class QueueConflict(Exception):
    pass


@transaction.atomic
def publish_day(run, day, actor):
    # Serialize policy selection for the comparison before reserving its cases.
    comparison = SimulationComparison.objects.select_for_update().only("id", "input_snapshot").get(pk=run.comparison_id)
    existing = WorkQueue.objects.filter(comparison_id=run.comparison_id, day=day).first()
    if existing:
        if existing.policy_id != run.policy_id:
            raise QueueConflict("This day was already published using another policy.")
        return existing

    plans = list(run.items.filter(day=day, completed_at__isnull=False).only("id", "external_id"))
    cases = {case.external_id: case for case in Case.objects.select_for_update().filter(
        external_id__in=[plan.external_id for plan in plans], status=Case.Status.OPEN,
    ).order_by("pk")}
    reserved = set(WorkItem.objects.filter(case_id__in=[case.pk for case in cases.values()], status__in=ACTIVE)
                   .values_list("case_id", flat=True))
    available = [(plan, cases[plan.external_id]) for plan in plans
                 if plan.external_id in cases and cases[plan.external_id].pk not in reserved]
    if not available:
        raise QueueConflict("This day has no available open cases to publish.")

    queue = WorkQueue.objects.create(comparison_id=run.comparison_id, policy_id=run.policy_id,
                                     day=day, excluded_count=len(plans) - len(available))
    items = []
    for plan, case in available:
        snapshot = comparison.input_snapshot[plan.external_id]
        items.append(WorkItem(queue=queue, plan=plan, case=case,
                              planned_minutes=snapshot["estimated_effort_minutes"],
                              planned_due_at=datetime.fromisoformat(snapshot["due_at"])))
    WorkItem.objects.bulk_create(items)
    AuditEvent.objects.create(actor=actor, action="publish_queue", entity_id=queue.pk)
    return queue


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
