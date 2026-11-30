from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from random import Random

import pytest
from django.test import Client
from django.urls import reverse

from operations.day_planning import day_plans, snapshot_cases
from operations.decision import CaseInput
from operations.ingestion import import_csv
from operations.models import AuditEvent, Case, SimulationComparison


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_case(key, impact, effort):
    return CaseInput(key, "review", START, START + timedelta(minutes=5), impact, effort)


def test_exact_selection_matches_exhaustive_oracle():
    rng = Random(17)
    for size in range(9):
        cases = [make_case(str(i), rng.randrange(11), rng.randint(1, 10)) for i in range(size)]
        subsets = [subset for k in range(size + 1) for subset in combinations(cases, k)]
        for capacity in range(16):
            feasible = [(sum(c.impact for c in s), -sum(c.effort for c in s)) for s in subsets
                        if sum(c.effort for c in s) <= capacity]
            plans = day_plans(cases, START, capacity)
            exact = plans[2]
            assert (exact.impact, -exact.minutes) == max(feasible)
            for plan in plans:
                chosen = [item.ranked.case for item in plan.selected]
                assert len(set(chosen)) == len(chosen)
                assert sum(c.effort for c in chosen) == plan.minutes <= capacity
                assert sum(c.impact for c in chosen) == plan.impact <= exact.impact
            assert exact == day_plans(cases[::-1], START, capacity)[2]


def test_known_tradeoff_and_limits():
    cases = [make_case("A", 9, 5), make_case("B", 6, 3), make_case("C", 6, 3)]
    fifo, _, optimal, protected = day_plans(cases, START, 6)
    assert (fifo.impact, optimal.impact, optimal.on_time) == (9, 12, 1)
    assert (protected.on_time, protected.impact) == (1, 9)
    assert [i.ranked.case.external_id for i in optimal.selected] == ["B", "C"]
    with pytest.raises(ValueError):
        day_plans(cases, START, 1441)
    with pytest.raises(ValueError):
        snapshot_cases(dict.fromkeys(range(1001)))


@pytest.mark.django_db
def test_read_only_capacity_exploration(client, django_user_model):
    snapshot = {k: {"category": "review", "impact": v, "estimated_effort_minutes": e,
                     "created_at": START.isoformat(), "due_at": START.isoformat()}
                for k, v, e in [("A", 9, 5), ("B", 6, 3), ("C", 6, 3)]}
    comparison = SimulationComparison.objects.create(as_of=START, days=2, daily_capacity=5, input_snapshot=snapshot)
    url = reverse("day-planning", args=[comparison.pk])
    assert client.get(url).status_code == 302
    client.force_login(django_user_model.objects.create_user("planner"))
    response = client.get(url, {"capacity": 6})
    assert response.status_code == 200
    assert b"gains 3 points over FIFO" in response.content
    assert [s["plans"][2].impact for s in response.context["scenarios"]] == [9, 12]
    assert len(client.get(url, {"capacity": 5}).context["scenarios"]) == 1
    assert client.get(url, {"capacity": -1}).context["form"].errors
    comparison.refresh_from_db()
    assert comparison.input_snapshot == snapshot and comparison.daily_capacity == 5
    assert not comparison.work_queues.exists()
    comparison.input_snapshot = dict.fromkeys(map(str, range(1001)))
    comparison.save()
    assert b"up to 1,000" in client.get(url).content


def test_deadline_objective_matches_independent_permutation_oracle():
    rng = Random(31)
    for size in range(7):
        cases = [CaseInput(str(i), "review", START, START + timedelta(seconds=rng.randint(-60, 900)),
                           rng.randrange(11), rng.randint(1, 8)) for i in range(size)]
        for capacity in (0, 1, 4, 10, 15):
            possible = [(0, 0, 0)]
            for count in range(1, size + 1):
                for order in permutations(cases, count):
                    elapsed = 0
                    for case in order:
                        elapsed += case.effort
                        if elapsed > capacity or START + timedelta(minutes=elapsed) > case.due_at:
                            break
                    else:
                        possible.append((count, sum(case.impact for case in order), -elapsed))
            plan = day_plans(cases, START, capacity)[3]
            assert plan.on_time == len(plan.selected)
            assert (plan.on_time, plan.impact, -plan.minutes) == max(possible)
            assert day_plans(cases[::-1], START, capacity)[3] == plan


@pytest.mark.django_db
def test_optimized_publication_rejects_stale_input_and_is_idempotent(django_user_model, monkeypatch):
    monkeypatch.setattr("operations.work_queue.timezone.now", lambda: START)
    operator = django_user_model.objects.create_user("reviewer")
    client = Client(enforce_csrf_checks=True)
    client.force_login(operator)
    import_csv(b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
               b"A,review,2026-01-01T00:00:00Z,2026-01-01T00:05:00Z,9,5,open\n", "cases.csv", operator)
    case = Case.objects.get(external_id="A")
    snapshot = {"A": {"category": case.category, "impact": case.impact, "estimated_effort_minutes": 5,
                      "created_at": START.isoformat(), "due_at": case.due_at.isoformat()}}
    comparison = SimulationComparison.objects.create(as_of=START, daily_capacity=5, days=2,
                                                     input_snapshot=snapshot)
    preview = reverse("day-planning", args=[comparison.pk])
    publish = reverse("publish-day-plan", args=[comparison.pk])
    page = client.get(preview, {"capacity": 5, "objective": "protect-deadlines"})
    assert b"Publish Protect deadlines" in page.content
    assert b"Publish Protect deadlines" not in client.get(
        preview, {"capacity": 6, "objective": "protect-deadlines"}).content
    assert client.get(publish).status_code == 405
    assert client.post(publish, {"objective": "protect-deadlines"}).status_code == 403
    data = {"objective": "protect-deadlines", "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    Case.objects.filter(pk=case.pk).update(impact=8)
    assert client.post(publish, data).status_code == 409
    assert not comparison.runs.exists() and not comparison.work_queues.exists()
    Case.objects.filter(pk=case.pk).update(impact=9)
    monkeypatch.setattr("operations.work_queue.timezone.now", lambda: START + timedelta(seconds=1))
    assert client.post(publish, data).status_code == 409
    assert not comparison.runs.exists()
    monkeypatch.setattr("operations.work_queue.timezone.now", lambda: START)
    first = client.post(publish, data)
    assert first.status_code == 302
    assert client.post(publish, data).url == first.url
    queue = comparison.work_queues.get()
    assert queue.items.get().case_id == case.pk
    assert AuditEvent.objects.filter(action="publish_queue", actor=operator).count() == 1
    assert client.post(publish, {**data, "objective": "maximum-impact"}).status_code == 409
