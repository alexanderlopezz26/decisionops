from datetime import timedelta

from .day_planning import OPTIMIZED, DayPlan
from .decision import FIFO, Allocation, rank

MAX_WINDOW_CASES = 8
MAX_WINDOWS = 3


def multi_window_plan(cases, resume, windows, strategy):
    """Search assignments of eligible cases to ordered, disjoint windows or to pending."""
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
    cursors = [start for start, _ in windows]
    chosen = []
    best_score = None
    best = []

    def search(index, impact, minutes):
        nonlocal best_score, best
        if index == len(ordered):
            score = (len(chosen), impact, -minutes) if protect else (impact, -minutes)
            if best_score is None or score > best_score:
                best_score = score
                best = chosen.copy()
            return

        item = ordered[index]
        duration = timedelta(minutes=item.case.effort)
        # Try earlier windows first and leave the case pending last for deterministic ties.
        for slot, (_, end) in enumerate(windows):
            start = cursors[slot]
            finish = start + duration
            if finish > end or protect and finish > item.case.due_at:
                continue
            cursors[slot] = finish
            chosen.append(Allocation(item, day=1, completed_at=finish))
            search(index + 1, impact + item.case.impact, minutes + item.case.effort)
            chosen.pop()
            cursors[slot] = start
        search(index + 1, impact, minutes)

    search(0, 0, 0)
    best.sort(key=lambda allocation: allocation.completed_at)
    return DayPlan(strategy, OPTIMIZED[strategy], best,
                   sum(a.ranked.case.impact for a in best),
                   sum(a.ranked.case.effort for a in best),
                   sum(a.completed_at <= a.ranked.case.due_at for a in best))
