from datetime import timedelta

from django.db.models import Exists, OuterRef, Q

from .day_planning import MAX_CASES, OPTIMIZED, DayPlan, day_plans
from .decision import SLA_AWARE, CaseInput, allocate, rank
from .models import Case, WorkItem
from .multi_window import multi_window_plan
from .work_queue import ACTIVE, capacity_reservations

REPLAN_STRATEGIES = {"fifo": "FIFO", "weighted": "Weighted", "sla_aware": "SLA-Aware", **OPTIMIZED}
MINUTE = timedelta(minutes=1)


def queue_window(queue):
    start = queue.comparison.as_of + timedelta(days=queue.day - 1)
    return start, start + queue.comparison.daily_capacity * MINUTE


def _free_windows(resume, end, reserved):
    cursor = resume
    gaps = []
    for start, finish in sorted(reserved):
        if cursor >= end or start >= end:
            break
        if start > cursor:
            gaps.append((cursor, start))
        cursor = max(cursor, finish)
    if cursor < end:
        gaps.append((cursor, end))
    return gaps


def preview_replan(queue, resume, strategy, multi_window=False):
    day_start, day_end = queue_window(queue)
    if not day_start <= resume <= day_end:
        raise ValueError("Choose a resume time within the published day window.")

    # Read the queue, live case fields and shared reservations in one statement.
    active_for_case = WorkItem.objects.filter(case_id=OuterRef("case_id"), status__in=ACTIVE)
    items = list(WorkItem.objects.filter(Q(queue=queue) | capacity_reservations(resume, day_end))
                 .select_related("plan", "case").annotate(active_reservation=Exists(active_for_case))
                 .order_by("plan__completed_at", "plan__rank", "pk"))
    reserved = [(item.plan.completed_at - item.planned_minutes * MINUTE, item.plan.completed_at)
                for item in items if item.status != WorkItem.Status.DEFERRED and item.plan.completed_at > resume]
    gaps = _free_windows(resume, day_end, reserved)
    # The existing allocator assumes one continuous window. Equal budgets favor the earlier start.
    available = [(start, (end - start) // MINUTE) for start, end in gaps]
    start, capacity = max(available, default=(resume, 0), key=lambda slot: slot[1])

    rows = []
    eligible = []
    for item in items:
        if item.queue_id != queue.pk:
            continue
        case = item.case
        if item.status == WorkItem.Status.COMPLETED:
            disposition = "Completed"
        elif item.status in ACTIVE:
            disposition = "Reservation retained"
        elif case.status != Case.Status.OPEN:
            disposition = "Case closed"
        elif item.active_reservation:
            disposition = "Reserved in another queue"
        elif case.created_at > resume:
            disposition = "Case arrives after resume time"
        else:
            disposition = "Pending"
            eligible.append(CaseInput(case.external_id, case.category, case.created_at, case.due_at,
                                      case.impact, case.estimated_effort_minutes))
        rows.append({"item": item, "disposition": disposition})

    if len(eligible) > MAX_CASES:
        raise ValueError("This preview supports up to 1,000 eligible deferred cases.")
    if strategy not in REPLAN_STRATEGIES:
        raise ValueError("Choose a supported strategy.")
    alternative = None
    if multi_window:
        usable = [(gap_start, end) for gap_start, end in gaps if end - gap_start >= MINUTE]
        alternative = multi_window_plan(eligible, resume, usable, strategy)
    if strategy == "sla_aware":
        run = allocate(rank(eligible, SLA_AWARE, start), start, daily_capacity=capacity, days=1)
        completed = [item for item in run.items if item.completed_at]
        baseline = DayPlan("sla_aware", "SLA-Aware", completed, run.metrics["processed_impact"],
                           run.daily_minutes[0], run.metrics["on_time"])
    else:
        baseline = next(plan for plan in day_plans(eligible, start, capacity) if plan.key == strategy)
    plan = alternative or baseline
    estimates = {item.ranked.case.external_id: item for item in plan.selected}
    for row in rows:
        item = row["item"]
        estimate = estimates.get(item.case.external_id)
        if estimate:
            duration = estimate.ranked.case.effort * MINUTE
            row.update(disposition="Proposed", start=estimate.completed_at - duration,
                       finish=estimate.completed_at, minutes=estimate.ranked.case.effort)
            row["due"] = item.case.due_at
            row["sla"] = "Projected late" if estimate.completed_at > item.case.due_at else "Projected on time"
        elif row["disposition"] == "Pending":
            due = item.case.due_at
            duration = item.case.estimated_effort_minutes * MINUTE
            row["due"] = due
            if due <= resume:
                row["sla"] = "Already overdue"
            # Check each free gap independently. A case needs one uninterrupted slot.
            elif due <= day_end and not any(start + duration <= min(end, due) for start, end in gaps):
                row["sla"] = "No free slot before deadline"
            else:
                row["sla"] = "No finish proposed"
        elif item.status in ACTIVE:
            row["due"] = item.planned_due_at
            if item.planned_due_at <= resume:
                row["sla"] = "Already overdue"
            elif item.plan.completed_at > item.planned_due_at or item.plan.completed_at <= resume:
                row["sla"] = "Review retained work"

    return {"rows": rows, "plan": plan, "slot_start": start, "slot_end": start + capacity * MINUTE,
            "slot_capacity": capacity, "free_minutes": sum(minutes for _, minutes in available),
            "eligible": len(eligible), "baseline": baseline if multi_window else None}
