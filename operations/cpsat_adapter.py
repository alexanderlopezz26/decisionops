"""Optional Google OR-Tools CP-SAT adapter and runtime availability probe.

DecisionOps preserves its zero-dependency exact DP, Branch-and-Bound, and local-search
engines as the primary runtime (100% compatible with CPython 3.15.2 portable builds).
When Google OR-Tools is installed in a compatible Python runtime, this adapter builds
a deterministic CP-SAT interval-scheduling model for direct head-to-head comparison.
"""
from __future__ import annotations

import importlib.util
import sys
from time import perf_counter


def cpsat_availability() -> dict:
    """Report whether Google OR-Tools CP-SAT is importable in the current interpreter."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    spec = importlib.util.find_spec("ortools")
    if spec is None:
        return {
            "available": False,
            "python_version": py_ver,
            "reason": (
                f"Google OR-Tools binary wheels are not installed/available for CPython {py_ver}. "
                "DecisionOps uses its native exact DP, Branch-and-Bound, and local-search solvers."
            ),
        }
    try:
        from ortools.sat.python import cp_model  # noqa: F401
        import ortools

        return {
            "available": True,
            "python_version": py_ver,
            "version": getattr(ortools, "__version__", "unknown"),
            "reason": "Google OR-Tools CP-SAT is available.",
        }
    except Exception as exc:
        return {
            "available": False,
            "python_version": py_ver,
            "reason": f"OR-Tools import failed ({type(exc).__name__}): {exc}",
        }


def solve_with_cpsat(tasks, resources, *, as_of, strict_sla=False, soft_weights=None, time_limit_s=2.0):
    """Solve a resource-constrained task plan using Google OR-Tools CP-SAT if installed."""
    info = cpsat_availability()
    if not info["available"]:
        raise RuntimeError(info["reason"])

    from ortools.sat.python import cp_model

    started = perf_counter()
    model = cp_model.CpModel()
    horizon = 1440
    task_map = {t.external_id: idx for idx, t in enumerate(tasks)}
    active_resources = [r for r in resources if r.is_active and r.is_available_on(as_of)]

    presences = {}
    starts = {}
    ends = {}
    task_assigned = {}

    for ti, task in enumerate(tasks):
        due_offset = int((task.due_at - as_of).total_seconds() // 60)
        literals = []
        t_start = model.NewIntVar(0, horizon, f"s_{ti}")
        t_end = model.NewIntVar(0, horizon, f"e_{ti}")
        starts[ti] = t_start
        ends[ti] = t_end

        for ri, res in enumerate(active_resources):
            if not res.can_handle_static(task):
                continue
            earliest = max(res.shift_start_minute, task.earliest_start_minute)
            latest = min(res.shift_end_minute, task.latest_finish_minute)
            if strict_sla:
                latest = min(latest, due_offset)
            if earliest + task.effort > latest or task.effort > res.effective_capacity():
                continue

            lit = model.NewBoolVar(f"x_{ti}_{ri}")
            s_var = model.NewIntVar(earliest, latest - task.effort, f"sr_{ti}_{ri}")
            e_var = model.NewIntVar(earliest + task.effort, latest, f"er_{ti}_{ri}")
            interval = model.NewOptionalIntervalVar(s_var, task.effort, e_var, lit, f"iv_{ti}_{ri}")
            model.Add(t_start == s_var).OnlyEnforceIf(lit)
            model.Add(t_end == e_var).OnlyEnforceIf(lit)
            presences[(ti, ri)] = (lit, s_var, e_var, interval)
            literals.append(lit)

        if literals:
            assigned_var = model.NewBoolVar(f"assigned_{ti}")
            model.Add(sum(literals) == assigned_var)
            task_assigned[ti] = assigned_var
        else:
            task_assigned[ti] = model.NewConstant(0)

    # Resource no-overlap, unavailable windows, capacity, and max_cases_per_day.
    for ri, res in enumerate(active_resources):
        intervals = []
        efforts = []
        counts = []
        for u_start, u_end in res.unavailable_windows:
            if 0 <= u_start < u_end <= horizon:
                intervals.append(model.NewFixedSizeIntervalVar(u_start, u_end - u_start, f"unavail_{ri}_{u_start}"))
        for ti, task in enumerate(tasks):
            entry = presences.get((ti, ri))
            if entry is not None:
                lit, _s, _e, iv = entry
                intervals.append(iv)
                efforts.append(lit * task.effort)
                counts.append(lit)
        if intervals:
            model.AddNoOverlap(intervals)
        if efforts:
            model.Add(sum(efforts) <= res.effective_capacity())
        if counts and res.max_cases_per_day is not None:
            model.Add(sum(counts) <= res.max_cases_per_day)

    # Task dependencies (predecessor must be scheduled and finish before dependent starts).
    for ti, task in enumerate(tasks):
        for dep_id in task.dependencies:
            dep_idx = task_map.get(dep_id)
            if dep_idx is None:
                model.Add(task_assigned[ti] == 0)
            else:
                model.Add(task_assigned[ti] <= task_assigned[dep_idx])
                model.Add(starts[ti] >= ends[dep_idx]).OnlyEnforceIf(task_assigned[ti])

    # Objective: maximize scaled impact + SLA protection - cost.
    w_impact = int(round((soft_weights.impact if soft_weights else 1.0) * 100))
    w_sla = int(round((soft_weights.sla if soft_weights else 1.2) * 50))
    w_cost = int(round((soft_weights.cost if soft_weights else 0.15) * 10))
    obj_terms = []
    for (ti, ri), (lit, _s, e_var, _iv) in presences.items():
        task = tasks[ti]
        res = active_resources[ri]
        due_offset = int((task.due_at - as_of).total_seconds() // 60)
        on_time = model.NewBoolVar(f"ot_{ti}_{ri}")
        model.Add(e_var <= due_offset).OnlyEnforceIf([lit, on_time])
        model.Add(e_var >= due_offset + 1).OnlyEnforceIf([lit, on_time.Not()])
        model.Add(on_time <= lit)
        cost_cents = int(round(float(res.hourly_cost) * task.effort / 60.0 + float(task.cost)))
        obj_terms.append(lit * (task.impact * w_impact - cost_cents * w_cost) + on_time * (100 * w_sla))
    model.Maximize(sum(obj_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit_s)
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 42
    status = solver.Solve(model)
    elapsed_ms = round((perf_counter() - started) * 1000.0, 3)

    chosen = []
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (ti, ri), (lit, s_var, e_var, _iv) in presences.items():
            if solver.Value(lit) == 1:
                chosen.append((ti, active_resources[ri].code, solver.Value(s_var), solver.Value(e_var)))

    return {
        "status": solver.StatusName(status),
        "elapsed_ms": elapsed_ms,
        "assignments": chosen,
    }
