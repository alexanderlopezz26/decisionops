from time import perf_counter

from django.db import transaction

from .decision import POLICIES, CaseInput, allocate, rank
from .models import AuditEvent, Case, PolicyVersion, SimulationComparison, SimulationItem, SimulationRun

MAX_BACKLOG = 10_000


def compare_backlog(*, as_of, days, capacity, actor):
    fields = ("external_id", "category", "created_at", "due_at", "impact", "estimated_effort_minutes")
    rows = Case.objects.filter(status=Case.Status.OPEN, created_at__lte=as_of).order_by("external_id")
    cases = [CaseInput(*row) for row in rows.values_list(*fields)[:MAX_BACKLOG + 1]]
    if len(cases) > MAX_BACKLOG:
        raise ValueError("Comparison supports at most 10,000 open cases; choose an earlier reference time.")
    snapshot = {case.external_id: {
        "category": case.category, "created_at": case.created_at.isoformat(), "due_at": case.due_at.isoformat(),
        "impact": case.impact, "estimated_effort_minutes": case.effort,
    } for case in cases}

    computed = []
    for policy in POLICIES:
        started = perf_counter()
        result = allocate(rank(cases, policy, as_of), as_of, daily_capacity=capacity, days=days)
        elapsed_ms = round((perf_counter() - started) * 1000, 3)
        computed.append((policy, result, elapsed_ms))

    with transaction.atomic():
        comparison = SimulationComparison.objects.create(as_of=as_of, days=days, daily_capacity=capacity, input_snapshot=snapshot)
        for policy, result, elapsed_ms in computed:
            weights = dict(policy.weights)
            version, _ = PolicyVersion.objects.get_or_create(name=policy.name, version=policy.version, defaults={"weights": weights})
            if version.weights != weights:
                raise RuntimeError("Policy weights changed without increasing the version.")
            run = SimulationRun.objects.create(comparison=comparison, policy=version, daily_minutes=list(result.daily_minutes),
                                               metrics=result.metrics, elapsed_ms=elapsed_ms)
            SimulationItem.objects.bulk_create([
                SimulationItem(run=run, rank=position, external_id=item.ranked.case.external_id,
                               score=item.ranked.score, contributions=item.ranked.contributions,
                               day=item.day, completed_at=item.completed_at)
                for position, item in enumerate(result.items, start=1)
            ], batch_size=1000)
        AuditEvent.objects.create(actor=actor, action="compare_policies", entity_id=comparison.pk)
    return comparison
