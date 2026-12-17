from datetime import datetime, timedelta, timezone
from itertools import combinations_with_replacement, permutations
from random import Random

import pytest

from operations.decision import CaseInput
from operations.management.commands.benchmark_multi_window import _search_counts, scenarios
from operations.multi_window import multi_window_plan

START = datetime(2026, 1, 2, 9, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)


def make_case(index, due, impact, effort):
    return CaseInput(f"case-{index}", "review", START - MINUTE, START + due * MINUTE, impact, effort)


def oracle(cases, windows, protect):
    best = (0, 0, 0) if protect else (0, 0)
    # Enumerate independently of FIFO or deadline ordering, allowing every feasible permutation.
    for count in range(1, len(cases) + 1):
        for sequence in permutations(cases, count):
            for slots in combinations_with_replacement(range(len(windows)), count):
                finishes = [start for start, _ in windows]
                for case, slot in zip(sequence, slots):
                    finishes[slot] += case.effort * MINUTE
                    if finishes[slot] > windows[slot][1] or protect and finishes[slot] > case.due_at:
                        break
                else:
                    score = (sum(c.impact for c in sequence), -sum(c.effort for c in sequence))
                    best = max(best, (count, *score) if protect else score)
    return best


@pytest.mark.parametrize("strategy", ["maximum-impact", "protect-deadlines"])
def test_bounded_solver_matches_independent_oracle(strategy):
    rng = Random(431)
    protect = strategy == "protect-deadlines"
    for _ in range(24):
        windows = [(START + offset * MINUTE, START + (offset + rng.randint(1, 5)) * MINUTE)
                   for offset in range(0, 7 * rng.randint(1, 3), 7)]
        cases = [make_case(i, rng.randint(0, 20), rng.randint(0, 4), rng.randint(1, 6))
                 for i in range(rng.randint(1, 4))]
        plan = multi_window_plan(cases, START, windows, strategy)
        score = (plan.impact, -plan.minutes)
        assert ((len(plan.selected), *score) if protect else score) == oracle(cases, windows, protect)
        assert plan == multi_window_plan(list(reversed(cases)), START, windows, strategy)
        assert len({item.ranked.case.external_id for item in plan.selected}) == len(plan.selected)
        previous_finish = START
        for item in plan.selected:
            finish = item.completed_at
            start = finish - item.ranked.case.effort * MINUTE
            assert previous_finish <= start
            assert any(left <= start < finish <= right for left, right in windows)
            assert not protect or finish <= item.ranked.case.due_at
            previous_finish = finish


def test_exact_limits_and_empty_calendar():
    cases = [make_case(i, 30, 1, 1) for i in range(13)]
    windows = [(START + i * MINUTE, START + (i + 12) * MINUTE) for i in (0, 20, 40, 60, 80)]
    full = multi_window_plan(cases[:12], START, windows[:4], "maximum-impact")
    assert len(full.selected) == 12
    assert full.selected[-1].completed_at == windows[0][1]
    assert not multi_window_plan(cases[:12], START, [], "protect-deadlines").selected
    with pytest.raises(ValueError, match="up to 12 eligible cases and 4 usable gaps"):
        multi_window_plan(cases, START, windows[:4], "maximum-impact")
    with pytest.raises(ValueError, match="up to 12 eligible cases and 4 usable gaps"):
        multi_window_plan(cases[:12], START, windows, "maximum-impact")


@pytest.mark.parametrize("strategy", ["maximum-impact", "protect-deadlines"])
def test_benchmark_shapes_on_small_oracle_inputs(strategy):
    protect = strategy == "protect-deadlines"
    for name, cases, windows in scenarios():
        if len(cases) > 4 and name not in {"deadline-wall", "indivisible-no-fit"}:
            continue
        cases = cases[:4]
        plan = multi_window_plan(cases, START, windows, strategy)
        score = (plan.impact, -plan.minutes)
        assert ((len(plan.selected), *score) if protect else score) == oracle(cases, windows, protect)


def test_benchmark_search_counts_at_opposite_extremes():
    by_shape = {(name, len(cases), len(windows)): (cases, windows) for name, cases, windows in scenarios()}
    assert _search_counts(*by_shape[("open-ties", 6, 3)], protect=False) == {
        "visited_prefixes": 5_461, "rejected_placements": 0, "feasible_leaves": 4_096,
    }
    assert _search_counts(*by_shape[("indivisible-no-fit", 8, 3)], protect=False) == {
        "visited_prefixes": 9, "rejected_placements": 24, "feasible_leaves": 1,
    }
