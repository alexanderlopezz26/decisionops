from datetime import datetime, timedelta, timezone

import pytest

from operations.decision import CaseInput, FIFO, WEIGHTED, allocate, rank

AS_OF = datetime(2026, 1, 15, 9, tzinfo=timezone.utc)


def case(identifier, *, hours=24, due_hours=24, impact=50, effort=30):
    return CaseInput(identifier, "review", AS_OF - timedelta(hours=hours), AS_OF + timedelta(hours=due_hours), impact, effort)


def test_fifo_breaks_ties_by_id_and_excludes_future_work():
    cases = [case("b"), case("a"), case("c", hours=-4), case("old", hours=25)]
    assert [item.case.external_id for item in rank(cases, FIFO, AS_OF)] == ["old", "a", "b"]


def test_weighted_score_is_explained_and_deterministic():
    cases = [case("low", due_hours=72, impact=0, effort=120), case("urgent", due_hours=0, impact=100, effort=15)]
    ranked = rank(cases, WEIGHTED, AS_OF)
    assert ranked == rank(reversed(cases), WEIGHTED, AS_OF)
    assert ranked[0].case.external_id == "urgent"
    assert ranked[0].score == pytest.approx(sum(ranked[0].contributions.values()))
    assert set(ranked[0].contributions) == set(WEIGHTED.weights)
    assert all(0 <= item.score <= 1 for item in ranked)


def test_allocation_carries_cases_forward_and_handles_impossible_cases():
    cases = [case("first", hours=50, effort=35), case("long", hours=40, effort=40),
             case("short", hours=30, effort=15), case("impossible", hours=20, effort=51)]
    result = allocate(rank(cases, FIFO, AS_OF), AS_OF, daily_capacity=50, days=2)
    assert result.daily_minutes == (50, 40)
    assert [item.ranked.case.external_id for item in result.items if item.completed_at] == ["first", "long", "short"]
    assert result.metrics["processed"] == 3
    assert result.metrics["ineligible"] == 1
    assert result.metrics["on_time"] == 2


def test_zero_capacity_and_empty_backlog():
    empty = allocate([], AS_OF, daily_capacity=0, days=3)
    pending = allocate(rank([case("a", due_hours=-1)], FIFO, AS_OF), AS_OF, daily_capacity=0, days=3)
    assert empty.daily_minutes == (0, 0, 0)
    assert empty.metrics["sla_met_pct"] is None
    assert pending.metrics["ineligible"] == 1 and pending.metrics["open_overdue"] == 1
