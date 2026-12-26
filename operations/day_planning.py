"""Read-only first-day planning for an existing simulation snapshot."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from .decision import FIFO, WEIGHTED, CaseInput, allocate, rank


MAX_CASES = 1000
OPTIMIZED = {"maximum-impact": "Maximum impact", "protect-deadlines": "Protect deadlines"}


@dataclass
class DayPlan:
    key: str
    strategy: str
    selected: list
    impact: int
    minutes: int
    on_time: int


def _maximum_impact_table(fifo, max_capacity):
    # best[b] is the maximum impact attainable using at most b minutes.
    best = [0] * (max_capacity + 1)
    choices = []
    for item in fifo:
        case = item.case
        take = bytearray(max_capacity + 1)
        # Descending budgets keep this case from consuming capacity twice.
        for budget in range(max_capacity, case.effort - 1, -1):
            candidate = best[budget - case.effort] + case.impact
            if candidate > best[budget]:
                best[budget] = candidate
                take[budget] = 1
        choices.append(take)
    return best, choices


def _reconstruct_maximum_impact(fifo, best, choices, capacity):
    # Trace the earliest budget <= capacity attaining the optimum to minimize used minutes.
    opt = best[capacity]
    budget = best.index(opt, 0, capacity + 1)
    selected = []
    for item, take in reversed(list(zip(fifo, choices))):
        if take[budget]:
            selected.append(item)
            budget -= item.case.effort
    return list(reversed(selected))


def _maximum_impact(fifo, capacity):
    best, choices = _maximum_impact_table(fifo, capacity)
    return _reconstruct_maximum_impact(fifo, best, choices, capacity)


def _protect_deadlines_table(fifo, as_of, max_capacity):
    # A feasible on-time subset remains feasible in earliest-deadline order.
    ordered = sorted(fifo, key=lambda item: item.case.due_at)
    # Each reachable minute stores the best (on-time count, impact) at that exact finish.
    best = [None] * (max_capacity + 1)
    best[0] = (0, 0)
    choices = []
    for item in ordered:
        case = item.case
        deadline = (case.due_at - as_of) // timedelta(minutes=1)
        take = bytearray(max_capacity + 1)
        for finish in range(min(deadline, max_capacity), case.effort - 1, -1):
            previous = best[finish - case.effort]
            if previous is None:
                continue
            candidate = (previous[0] + 1, previous[1] + case.impact)
            if best[finish] is None or candidate > best[finish]:
                best[finish] = candidate
                take[finish] = 1
        choices.append(take)
    return ordered, best, choices


def _reconstruct_protect_deadlines(ordered, best, choices, capacity):
    prefix = best[:capacity + 1]
    opt = max(value for value in prefix if value is not None)
    finish = prefix.index(opt)
    selected = []
    for item, take in reversed(list(zip(ordered, choices))):
        if take[finish]:
            selected.append(item)
            finish -= item.case.effort
    return list(reversed(selected))


def _protect_deadlines(fifo, as_of, capacity):
    ordered, best, choices = _protect_deadlines_table(fifo, as_of, capacity)
    return _reconstruct_protect_deadlines(ordered, best, choices, capacity)


def day_plans_for_capacities(cases, as_of, capacities, objective):
    """Evaluate one objective across multiple capacities using a single DP table build."""
    if len(cases) > MAX_CASES:
        raise ValueError("Day planning supports up to 1,000 cases and 0–1,440 minutes.")
    caps = sorted(set(capacities))
    if not caps or caps[0] < 0 or caps[-1] > 1440:
        raise ValueError("Day planning supports up to 1,000 cases and 0–1,440 minutes.")
    max_cap = caps[-1]
    fifo = rank(cases, FIFO, as_of)

    key = objective if objective in {"fifo", "weighted", "maximum-impact", "protect-deadlines"} else "maximum-impact"
    results = {}
    if key == "fifo":
        for cap in caps:
            run = allocate(fifo, as_of, daily_capacity=cap, days=1)
            completed = [item for item in run.items if item.completed_at]
            results[cap] = DayPlan("fifo", "FIFO", completed, run.metrics["processed_impact"],
                                   run.daily_minutes[0], run.metrics["on_time"])
    elif key == "weighted":
        weighted = rank(cases, WEIGHTED, as_of)
        for cap in caps:
            run = allocate(weighted, as_of, daily_capacity=cap, days=1)
            completed = [item for item in run.items if item.completed_at]
            results[cap] = DayPlan("weighted", "Weighted", completed, run.metrics["processed_impact"],
                                   run.daily_minutes[0], run.metrics["on_time"])
    elif key == "protect-deadlines":
        ordered, best, choices = _protect_deadlines_table(fifo, as_of, max_cap)
        for cap in caps:
            selected = _reconstruct_protect_deadlines(ordered, best, choices, cap)
            run = allocate(selected, as_of, daily_capacity=cap, days=1)
            completed = [item for item in run.items if item.completed_at]
            results[cap] = DayPlan("protect-deadlines", OPTIMIZED["protect-deadlines"], completed,
                                   run.metrics["processed_impact"], run.daily_minutes[0], run.metrics["on_time"])
    else:
        best, choices = _maximum_impact_table(fifo, max_cap)
        for cap in caps:
            selected = _reconstruct_maximum_impact(fifo, best, choices, cap)
            run = allocate(selected, as_of, daily_capacity=cap, days=1)
            completed = [item for item in run.items if item.completed_at]
            results[cap] = DayPlan("maximum-impact", OPTIMIZED["maximum-impact"], completed,
                                   run.metrics["processed_impact"], run.daily_minutes[0], run.metrics["on_time"])
    return results


def day_plans(cases, as_of, capacity):
    if len(cases) > MAX_CASES or not 0 <= capacity <= 1440:
        raise ValueError("Day planning supports up to 1,000 cases and 0–1,440 minutes.")
    fifo = rank(cases, FIFO, as_of)
    weighted = rank(cases, WEIGHTED, as_of)
    optimal = _maximum_impact(fifo, capacity)
    protected = _protect_deadlines(fifo, as_of, capacity)

    plans = []
    for key, label, ordered in (("fifo", "FIFO", fifo), ("weighted", "Weighted", weighted),
                                ("maximum-impact", OPTIMIZED["maximum-impact"], optimal),
                                ("protect-deadlines", OPTIMIZED["protect-deadlines"], protected)):
        run = allocate(ordered, as_of, daily_capacity=capacity, days=1)
        completed = [item for item in run.items if item.completed_at]
        plans.append(DayPlan(key, label, completed, run.metrics["processed_impact"], run.daily_minutes[0],
                             run.metrics["on_time"]))
    return plans


def snapshot_cases(snapshot):
    if len(snapshot) > MAX_CASES:
        raise ValueError("Day planning supports up to 1,000 cases in the saved comparison.")
    return [CaseInput(key, row["category"], datetime.fromisoformat(row["created_at"]),
                      datetime.fromisoformat(row["due_at"]), row["impact"], row["estimated_effort_minutes"])
            for key, row in snapshot.items()]
