from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil
from statistics import mean
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class CaseInput:
    external_id: str
    category: str
    created_at: datetime
    due_at: datetime
    impact: int
    effort: int


@dataclass(frozen=True)
class Policy:
    name: str
    version: int
    weights: Mapping[str, float]


FIFO = Policy("fifo", 1, MappingProxyType({}))
WEIGHTED = Policy("weighted", 1, MappingProxyType({
    "urgency": 0.40, "impact": 0.30, "age": 0.20, "effort_efficiency": 0.10,
}))
SLA_AWARE = Policy("sla_aware", 1, MappingProxyType({
    "sla_rescue": 0.55, "impact": 0.20, "value_density": 0.15, "age": 0.10,
}))
POLICIES = (FIFO, WEIGHTED, SLA_AWARE)
POLICY_LABELS = {
    "fifo": "FIFO",
    "weighted": "Weighted",
    "sla_aware": "SLA-Aware",
}


@dataclass(frozen=True)
class RankedCase:
    case: CaseInput
    score: float | None
    contributions: dict[str, float]


@dataclass(frozen=True)
class Allocation:
    ranked: RankedCase
    day: int | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True)
class RunResult:
    items: tuple[Allocation, ...]
    daily_minutes: tuple[int, ...]
    metrics: dict


def _bounded_ratio(value, limit):
    return min(1.0, max(0.0, value / limit))


def case_sla_status(case, as_of):
    """Classify a case's SLA rescue feasibility at reference time."""
    slack_minutes = (case.due_at - as_of).total_seconds() / 60 - case.effort
    if slack_minutes < 0:
        return "breached", round(slack_minutes, 1)
    if slack_minutes <= 24 * 60:
        return "at_risk", round(slack_minutes, 1)
    return "on_track", round(slack_minutes, 1)


def _contributions(case, as_of, weights):
    hours_until_due = (case.due_at - as_of).total_seconds() / 3600
    slack_hours = hours_until_due - (case.effort / 60)
    wait_days = (as_of - case.created_at).total_seconds() / 86400
    sla_rescue = 0.0 if slack_hours < 0 else 0.50 + 0.50 * (1.0 - _bounded_ratio(slack_hours, 168))
    normalized = {
        "urgency": 1 - _bounded_ratio(hours_until_due, 168),
        "sla_rescue": sla_rescue,
        "impact": case.impact / 100,
        "value_density": _bounded_ratio(case.impact / case.effort, 2.0),
        "age": _bounded_ratio(wait_days, 30),
        "effort_efficiency": 1 - _bounded_ratio(case.effort - 15, 105),
    }
    return {name: normalized[name] * weight for name, weight in weights.items()}


def rank(cases, policy, as_of):
    if policy not in POLICIES:
        raise ValueError("Unsupported policy version.")
    ranked = []
    for case in cases:
        if case.created_at <= as_of:
            contributions = _contributions(case, as_of, policy.weights) if policy.weights else {}
            ranked.append(RankedCase(case, round(sum(contributions.values()), 12) if contributions else None, contributions))
    return sorted(ranked, key=lambda item: (-(item.score or 0), item.case.created_at, item.case.external_id))


def _minutes(delta):
    return delta.total_seconds() / 60


def _metrics(items, daily, as_of, capacity):
    cutoff = as_of + timedelta(days=len(daily))
    completed = [item for item in items if item.completed_at is not None]
    pending = [item for item in items if item.completed_at is None]
    late = [item for item in completed if item.completed_at > item.ranked.case.due_at]
    overdue = [item for item in pending if item.ranked.case.due_at < cutoff]
    wait = sorted(_minutes(item.completed_at - timedelta(minutes=item.ranked.case.effort) - item.ranked.case.created_at)
                  for item in completed)
    total_capacity = capacity * len(daily)
    return {
        "processed": len(completed), "on_time": len(completed) - len(late),
        "sla_met_pct": round(100 * (len(completed) - len(late)) / len(completed), 2) if completed else None,
        "late_completed": len(late), "open_overdue": len(overdue),
        "delay_minutes": round(sum(_minutes((item.completed_at or cutoff) - item.ranked.case.due_at) for item in late + overdue), 2),
        "processed_impact": sum(item.ranked.case.impact for item in completed),
        "utilization_pct": round(100 * sum(daily) / total_capacity, 2) if total_capacity else None,
        "mean_wait_minutes": round(mean(wait), 2) if wait else None,
        "p95_wait_minutes": round(wait[ceil(len(wait) * 0.95) - 1], 2) if wait else None,
        "ineligible": sum(item.ranked.case.effort > capacity for item in items),
        "pending": len(pending),
        "long_pending_eligible": sum(120 <= item.ranked.case.effort <= capacity for item in pending),
        "long_eligible": sum(120 <= item.ranked.case.effort <= capacity for item in items),
    }


def allocate(ranked, as_of, *, daily_capacity, days):
    if not 0 <= daily_capacity <= 1440 or not 1 <= days <= 30:
        raise ValueError("Expected 0–1,440 minutes per day and a 1–30 day horizon.")
    items = [Allocation(item) for item in ranked]
    queue = [index for index, item in enumerate(items) if item.ranked.case.effort <= daily_capacity]
    daily = []
    for offset in range(days):
        consumed = 0
        remaining = []
        start = as_of + timedelta(days=offset)
        for index in queue:
            item = items[index]
            effort = item.ranked.case.effort
            if consumed + effort > daily_capacity:
                remaining.append(index)
                continue
            consumed += effort
            items[index] = Allocation(item.ranked, offset + 1, start + timedelta(minutes=consumed))
        queue = remaining
        daily.append(consumed)
    return RunResult(tuple(items), tuple(daily), _metrics(items, daily, as_of, daily_capacity))
