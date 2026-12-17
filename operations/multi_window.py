from datetime import timedelta

from .day_planning import OPTIMIZED, DayPlan
from .decision import FIFO, Allocation, rank

MAX_WINDOW_CASES = 12
MAX_WINDOWS = 4
MINUTE = timedelta(minutes=1)


def _max_additional_count(efforts_sorted, remaining_cap):
    """Exact upper bound on how many remaining cases can fit in remaining_cap minutes."""
    count = 0
    used = 0
    for effort in efforts_sorted:
        if used + effort > remaining_cap:
            break
        used += effort
        count += 1
    return count


def _fractional_impact_bound(density_sorted, remaining_cap):
    """Sound integer upper bound on additional impact via fractional knapsack."""
    if remaining_cap <= 0:
        return 0
    bound = 0.0
    cap = remaining_cap
    for impact, effort in density_sorted:
        if effort <= cap:
            bound += impact
            cap -= effort
            if cap == 0:
                break
        else:
            bound += impact * (cap / effort)
            break
    return int(bound + 1e-9)


def _min_effort_for_impact(density_sorted, target_impact):
    """Sound lower bound on minutes needed to reach target_impact."""
    if target_impact <= 0:
        return 0.0
    effort_sum = 0.0
    rem = float(target_impact)
    for impact, effort in density_sorted:
        if impact <= rem:
            effort_sum += effort
            rem -= impact
            if rem <= 0:
                return effort_sum
        else:
            effort_sum += effort * (rem / impact)
            return effort_sum
    return float("inf")


def multi_window_plan(cases, resume, windows, strategy):
    """Exact branch-and-bound assignment of eligible cases to disjoint windows or pending."""
    if strategy not in OPTIMIZED:
        raise ValueError("Multiple gaps require Maximum impact or Protect deadlines.")
    if len(cases) > MAX_WINDOW_CASES or len(windows) > MAX_WINDOWS:
        raise ValueError(f"Multiple gaps support up to {MAX_WINDOW_CASES} eligible cases and "
                         f"{MAX_WINDOWS} usable gaps. Clear the checkbox to use the largest gap.")

    protect = strategy == "protect-deadlines"
    ordered = rank(cases, FIFO, resume)
    if protect:
        # Within each assigned window, earliest deadline preserves feasibility for released cases.
        ordered.sort(key=lambda item: item.case.due_at)

    n = len(ordered)
    efforts = [item.case.effort for item in ordered]
    impacts = [item.case.impact for item in ordered]
    durations = [effort * MINUTE for effort in efforts]
    due_dates = [item.case.due_at for item in ordered]

    # Precompute per-suffix sorted efforts, impacts, and densities for O(n) exact bounds.
    suffix_efforts = [sorted(efforts[i:]) for i in range(n + 1)]
    suffix_impacts_desc = [sorted(impacts[i:], reverse=True) for i in range(n + 1)]
    suffix_densities = [
        sorted(
            ((impacts[j], efforts[j]) for j in range(i, n) if impacts[j] > 0),
            key=lambda pair: pair[0] / pair[1],
            reverse=True,
        )
        for i in range(n + 1)
    ]

    window_ends = [end for _, end in windows]
    cursors = [start for start, _ in windows]
    rem_mins = [(end - start) // MINUTE for start, end in windows]
    chosen = []
    best_score = None
    best = []

    def search(index, impact, minutes, total_rem):
        nonlocal best_score, best
        if index == n or total_rem <= 0:
            score = (len(chosen), impact, -minutes) if protect else (impact, -minutes)
            if best_score is None or score > best_score:
                best_score = score
                best = chosen.copy()
            return

        # Exact branch-and-bound pruning: prune only when strictly impossible to beat best_score.
        if best_score is not None:
            if protect:
                max_add = _max_additional_count(suffix_efforts[index], total_rem)
                max_count = len(chosen) + max_add
                if max_count < best_score[0]:
                    return
                if max_count == best_score[0]:
                    need_k = best_score[0] - len(chosen)
                    max_imp = impact + min(
                        sum(suffix_impacts_desc[index][:need_k]),
                        _fractional_impact_bound(suffix_densities[index], total_rem),
                    )
                    if max_imp < best_score[1]:
                        return
                    if max_imp == best_score[1]:
                        min_eff = sum(suffix_efforts[index][:need_k])
                        if minutes + min_eff >= -best_score[2]:
                            return
            else:
                max_imp = impact + _fractional_impact_bound(suffix_densities[index], total_rem)
                if max_imp < best_score[0]:
                    return
                if max_imp == best_score[0]:
                    min_eff = _min_effort_for_impact(suffix_densities[index], best_score[0] - impact)
                    if minutes + min_eff >= -best_score[1] - 1e-9:
                        return

        item = ordered[index]
        effort = efforts[index]
        duration = durations[index]
        due = due_dates[index]
        # Try earlier windows first and leave the case pending last for deterministic ties.
        for slot in range(len(windows)):
            if effort > rem_mins[slot]:
                continue
            start = cursors[slot]
            finish = start + duration
            if finish > window_ends[slot] or (protect and finish > due):
                continue
            cursors[slot] = finish
            rem_mins[slot] -= effort
            chosen.append(Allocation(item, day=1, completed_at=finish))
            search(index + 1, impact + impacts[index], minutes + effort, total_rem - effort)
            chosen.pop()
            rem_mins[slot] += effort
            cursors[slot] = start
        search(index + 1, impact, minutes, total_rem)

    search(0, 0, 0, sum(rem_mins))
    best.sort(key=lambda allocation: allocation.completed_at)
    return DayPlan(strategy, OPTIMIZED[strategy], best,
                   sum(a.ranked.case.impact for a in best),
                   sum(a.ranked.case.effort for a in best),
                   sum(a.completed_at <= a.ranked.case.due_at for a in best))
