"""Resource- and skill-constrained operational planning engine with conflict diagnosis.

Differentiates explicitly between:
- Hard constraints (never violated): skill compatibility, availability/shifts/blackouts,
  resource capacity & max load, max cases/day, team/category exclusions, execution windows,
  DAG task dependencies, and optional strict SLA deadlines.
- Soft constraints (weighted): impact maximization, SLA rescue/margin, load balance across
  resources, execution cost minimization, and team/work-type preferences.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from math import sqrt
from time import perf_counter

from .cpsat_adapter import cpsat_availability, solve_with_cpsat
from .decision import FIFO, SLA_AWARE, WEIGHTED, CaseInput, rank

MINUTE = timedelta(minutes=1)
EXACT_MAX_TASKS = 16
EXACT_MAX_RESOURCES = 6
EXACT_NODE_LIMIT = 40_000
SOLVER_CHOICES = {
    "fifo": "FIFO (Resource-Aware)",
    "weighted": "Weighted (Resource-Aware)",
    "sla_aware": "SLA-Aware (Resource-Aware)",
    "exact_bnb": "Exact Branch-and-Bound",
    "heuristic_ls": "Heuristic + Local Search",
    "cpsat": "Google OR-Tools CP-SAT (Optional)",
}


@dataclass(frozen=True)
class SoftWeights:
    impact: float = 1.0
    sla: float = 1.2
    balance: float = 0.35
    cost: float = 0.15
    preference: float = 0.25


@dataclass(frozen=True)
class TaskSpec:
    external_id: str
    category: str
    created_at: datetime
    due_at: datetime
    impact: int
    effort: int
    work_type: str = "incident"
    priority: str = "medium"
    cost: float = 0.0
    required_skills: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    earliest_start_minute: int = 0
    latest_finish_minute: int = 1440
    required_team: str = ""
    preferred_team: str = ""
    allowed_shifts: tuple[str, ...] = ()

    def to_case_input(self) -> CaseInput:
        return CaseInput(
            external_id=self.external_id,
            category=self.category,
            created_at=self.created_at,
            due_at=self.due_at,
            impact=self.impact,
            effort=self.effort,
        )


@dataclass(frozen=True)
class ResourceSpec:
    code: str
    name: str
    team_code: str = ""
    shift_name: str = "day"
    shift_start_minute: int = 0
    shift_end_minute: int = 480
    daily_capacity_minutes: int = 480
    max_load_pct: int = 100
    skills: tuple[str, ...] = ()
    hourly_cost: float = 50.0
    is_active: bool = True
    available: bool = True
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
    unavailable_windows: tuple[tuple[int, int], ...] = ()
    excluded_categories: tuple[str, ...] = ()
    preferred_work_types: tuple[str, ...] = ()
    max_cases_per_day: int | None = None

    def effective_capacity(self) -> int:
        shift_len = max(0, self.shift_end_minute - self.shift_start_minute)
        blocked = sum(
            max(0, min(end, self.shift_end_minute) - max(start, self.shift_start_minute))
            for start, end in self.unavailable_windows
            if end > start
        )
        usable_shift = max(0, shift_len - blocked)
        capped = int(min(self.daily_capacity_minutes, usable_shift) * (self.max_load_pct / 100.0))
        return max(0, capped)

    def is_available_on(self, as_of: datetime) -> bool:
        if not self.is_active or not self.available:
            return False
        if self.weekdays and as_of.weekday() not in self.weekdays:
            return False
        return self.effective_capacity() > 0

    def can_handle_static(self, task: TaskSpec) -> bool:
        """Check static hard constraints independent of current schedule load."""
        if task.required_skills and not set(task.required_skills).issubset(set(self.skills)):
            return False
        if task.required_team and self.team_code != task.required_team:
            return False
        if task.allowed_shifts and self.shift_name not in task.allowed_shifts:
            return False
        if task.category in self.excluded_categories:
            return False
        return True


@dataclass(frozen=True)
class ScheduledAssignment:
    task: TaskSpec
    resource_code: str
    resource_name: str
    team_code: str
    start_minute: int
    end_minute: int
    start_at: datetime
    completed_at: datetime
    on_time: bool
    sla_margin_minutes: float
    execution_cost: float
    soft_score: float
    reason: str


@dataclass(frozen=True)
class ConflictDetail:
    external_id: str
    category: str
    impact: int
    effort: int
    code: str
    hard_constraint: str
    reason: str
    recommendation: str


@dataclass
class ResourcePlanResult:
    solver: str
    solver_label: str
    strict_sla: bool
    feasible_all: bool
    hard_violations: int
    assignments: list[ScheduledAssignment]
    conflicts: list[ConflictDetail]
    recommendations: list[str]
    per_resource: list[dict]
    metrics: dict
    elapsed_ms: float
    solver_notes: dict = field(default_factory=dict)


def tasks_from_cases(cases) -> list[TaskSpec]:
    """Convert Django Case models (or dicts) into TaskSpec objects."""
    result = []
    for case in cases:
        constraints = case.constraints if isinstance(case.constraints, dict) else {}
        skills = tuple(str(s).strip().lower() for s in (case.required_skills or []) if str(s).strip())
        deps = tuple(str(d).strip() for d in (case.dependencies or []) if str(d).strip())
        allowed_shifts = tuple(str(s).strip().lower() for s in (constraints.get("allowed_shifts") or []) if str(s).strip())
        result.append(
            TaskSpec(
                external_id=case.external_id,
                category=case.category,
                created_at=case.created_at,
                due_at=case.due_at,
                impact=int(case.impact),
                effort=int(case.estimated_effort_minutes),
                work_type=str(getattr(case, "work_type", "incident") or "incident"),
                priority=str(getattr(case, "priority", "medium") or "medium"),
                cost=float(getattr(case, "cost", Decimal("0.00")) or 0.0),
                required_skills=skills,
                dependencies=deps,
                earliest_start_minute=max(0, int(constraints.get("earliest_start_minute", 0) or 0)),
                latest_finish_minute=min(1440, int(constraints.get("latest_finish_minute", 1440) or 1440)),
                required_team=str(constraints.get("required_team", "") or ""),
                preferred_team=str(constraints.get("preferred_team", "") or ""),
                allowed_shifts=allowed_shifts,
            )
        )
    return result


def resources_from_models(resources) -> list[ResourceSpec]:
    """Convert Django Resource models into ResourceSpec objects."""
    specs = []
    for res in resources:
        avail = res.availability if isinstance(res.availability, dict) else {}
        ac = res.assignment_constraints if isinstance(res.assignment_constraints, dict) else {}
        raw_unavail = avail.get("unavailable_windows") or []
        unavail = tuple(
            (int(w[0]), int(w[1]))
            for w in raw_unavail
            if isinstance(w, (list, tuple)) and len(w) == 2 and int(w[1]) > int(w[0])
        )
        weekdays_raw = avail.get("weekdays")
        weekdays = tuple(int(d) for d in weekdays_raw) if isinstance(weekdays_raw, list) and weekdays_raw else (0, 1, 2, 3, 4, 5, 6)
        specs.append(
            ResourceSpec(
                code=res.code,
                name=res.name,
                team_code=res.team.code if res.team_id and res.team else "",
                shift_name=str(res.shift_name or "day").lower(),
                shift_start_minute=int(res.shift_start_minute),
                shift_end_minute=int(res.shift_end_minute),
                daily_capacity_minutes=int(res.daily_capacity_minutes),
                max_load_pct=int(res.max_load_pct),
                skills=tuple(str(s).strip().lower() for s in (res.skills or []) if str(s).strip()),
                hourly_cost=float(res.hourly_cost or 0.0),
                is_active=bool(res.is_active),
                available=bool(avail.get("available", True)),
                weekdays=weekdays,
                unavailable_windows=unavail,
                excluded_categories=tuple(str(c).strip() for c in (ac.get("excluded_categories") or []) if str(c).strip()),
                preferred_work_types=tuple(str(w).strip().lower() for w in (ac.get("preferred_work_types") or []) if str(w).strip()),
                max_cases_per_day=int(ac["max_cases_per_day"]) if ac.get("max_cases_per_day") is not None else None,
            )
        )
    return specs


def _detect_dependency_cycles(tasks: list[TaskSpec]) -> tuple[list[TaskSpec], dict[str, list[str]]]:
    """Topological order for acyclic tasks + exact cycle paths for cyclic tasks."""
    by_id = {t.external_id: t for t in tasks}
    in_degree = {t.external_id: 0 for t in tasks}
    dependents: dict[str, list[str]] = {t.external_id: [] for t in tasks}

    for task in tasks:
        for dep in task.dependencies:
            if dep in by_id:
                in_degree[task.external_id] += 1
                dependents[dep].append(task.external_id)

    queue = deque(sorted(tid for tid, deg in in_degree.items() if deg == 0))
    topo = []
    while queue:
        tid = queue.popleft()
        topo.append(by_id[tid])
        for nxt in sorted(dependents[tid]):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    cyclic_ids = {tid for tid, deg in in_degree.items() if deg > 0}
    cycles: dict[str, list[str]] = {}
    for cid in sorted(cyclic_ids):
        # Trace one deterministic cycle path for diagnostic reporting.
        visited = []
        seen = {}
        cur = cid
        while cur in cyclic_ids and cur not in seen:
            seen[cur] = len(visited)
            visited.append(cur)
            next_deps = [d for d in by_id[cur].dependencies if d in cyclic_ids]
            if not next_deps:
                break
            cur = next_deps[0]
        if cur in seen:
            cycles[cid] = visited[seen[cur]:] + [cur]
        else:
            cycles[cid] = visited
    return topo, cycles


def _find_earliest_slot(
    res: ResourceSpec,
    occupied: list[tuple[int, int]],
    used_minutes: int,
    assigned_count: int,
    effort: int,
    earliest: int,
    latest: int,
) -> tuple[int, int] | None:
    """Find earliest valid [start, start + effort] slot respecting all resource hard limits."""
    if effort <= 0 or used_minutes + effort > res.effective_capacity():
        return None
    if res.max_cases_per_day is not None and assigned_count >= res.max_cases_per_day:
        return None

    win_start = max(res.shift_start_minute, earliest)
    win_end = min(res.shift_end_minute, latest)
    if win_start + effort > win_end:
        return None

    blocked = sorted(occupied + list(res.unavailable_windows))
    cursor = win_start
    for b_start, b_end in blocked:
        if b_end <= cursor:
            continue
        if b_start >= cursor + effort:
            if cursor + effort <= win_end:
                return cursor, cursor + effort
            return None
        cursor = max(cursor, b_end)
        if cursor + effort > win_end:
            return None
    if cursor + effort <= win_end:
        return cursor, cursor + effort
    return None


def _due_offset_minutes(task: TaskSpec, as_of: datetime) -> int:
    return int((task.due_at - as_of).total_seconds() // 60)


def _compute_soft_score(
    task: TaskSpec,
    res: ResourceSpec,
    end_minute: int,
    as_of: datetime,
    used_before: int,
    avg_util: float,
    weights: SoftWeights,
) -> tuple[float, float, bool]:
    due_offset = _due_offset_minutes(task, as_of)
    on_time = end_minute <= due_offset
    exec_cost = round(res.hourly_cost * (task.effort / 60.0) + task.cost, 2)

    impact_term = (task.impact / 100.0) * weights.impact
    sla_term = (1.0 if on_time else -0.35) * weights.sla
    cap = max(1, res.effective_capacity())
    new_util = (used_before + task.effort) / cap
    imbalance_penalty = max(0.0, new_util - avg_util) * weights.balance
    cost_penalty = min(2.0, exec_cost / 250.0) * weights.cost
    pref_bonus = 0.0
    if task.preferred_team and res.team_code == task.preferred_team:
        pref_bonus += 0.6 * weights.preference
    if task.work_type.lower() in res.preferred_work_types:
        pref_bonus += 0.4 * weights.preference

    score = round(impact_term + sla_term + pref_bonus - imbalance_penalty - cost_penalty, 4)
    return score, exec_cost, on_time


def _diagnose_unassigned(
    task: TaskSpec,
    active_resources: list[ResourceSpec],
    all_task_ids: set[str],
    scheduled_ends: dict[str, int],
    cycles: dict[str, list[str]],
    resource_used: dict[str, int],
    resource_counts: dict[str, int],
    as_of: datetime,
    strict_sla: bool,
) -> ConflictDetail:
    """Explain precisely why a task could not be placed without violating hard constraints."""
    if task.external_id in cycles:
        chain = " -> ".join(cycles[task.external_id])
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="cycle_dependency",
            hard_constraint="DAG dependency acyclicity",
            reason=f"Circular dependency prevents scheduling ({chain}).",
            recommendation=f"Break dependency cycle ({chain}) before replanning.",
        )

    missing_deps = [d for d in task.dependencies if d not in all_task_ids]
    if missing_deps:
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="missing_dependency",
            hard_constraint="Dependency existence",
            reason=f"Depends on missing task(s): {', '.join(missing_deps)}.",
            recommendation=f"Import or close predecessor(s) {', '.join(missing_deps)} first.",
        )

    unsched_deps = [d for d in task.dependencies if d not in scheduled_ends]
    if unsched_deps:
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="unscheduled_dependency",
            hard_constraint="Dependency ordering",
            reason=f"Blocked because predecessor(s) {', '.join(unsched_deps)} could not be scheduled.",
            recommendation=f"Resolve constraints blocking {', '.join(unsched_deps)} to unlock this task.",
        )

    if not active_resources:
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="no_available_resources",
            hard_constraint="Resource availability",
            reason="No active resources are available in this planning window.",
            recommendation="Activate or schedule at least one compatible resource.",
        )

    skill_matches = [r for r in active_resources if set(task.required_skills).issubset(set(r.skills))]
    if not skill_matches:
        available_skills = {s for r in active_resources for s in r.skills}
        missing_skills = sorted(set(task.required_skills) - available_skills)
        detail = ", ".join(missing_skills) if missing_skills else ", ".join(task.required_skills)
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="no_matching_skills",
            hard_constraint="Skill compatibility",
            reason=f"No available resource holds all required skills ({', '.join(task.required_skills)}).",
            recommendation=f"Assign or cross-train a resource with skill(s): {detail}.",
        )

    static_matches = [r for r in skill_matches if r.can_handle_static(task)]
    if not static_matches:
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="excluded_by_resource_rule",
            hard_constraint="Team/shift/category assignment rule",
            reason="Skill-compatible resources are blocked by team, shift, or category exclusion rules.",
            recommendation="Relax team/shift restrictions or assign an eligible resource to the required team.",
        )

    dep_ready = max((scheduled_ends[d] for d in task.dependencies), default=0)
    earliest = max(task.earliest_start_minute, dep_ready)
    due_offset = _due_offset_minutes(task, as_of)
    latest = min(task.latest_finish_minute, due_offset) if strict_sla else task.latest_finish_minute

    # Check if ANY static match could fit even when completely empty.
    fits_empty_no_sla = any(
        _find_earliest_slot(r, [], 0, 0, task.effort, earliest, task.latest_finish_minute) is not None
        for r in static_matches
    )
    if not fits_empty_no_sla:
        return ConflictDetail(
            external_id=task.external_id,
            category=task.category,
            impact=task.impact,
            effort=task.effort,
            code="shift_or_window_mismatch",
            hard_constraint="Shift & execution window",
            reason=(
                f"Effort ({task.effort} min) or window [{earliest}..{task.latest_finish_minute}m] "
                "cannot fit any compatible resource shift/availability."
            ),
            recommendation="Split task, widen execution window, or extend shift duration for compatible staff.",
        )

    if strict_sla:
        fits_empty_sla = any(
            _find_earliest_slot(r, [], 0, 0, task.effort, earliest, latest) is not None
            for r in static_matches
        )
        if not fits_empty_sla:
            deficit = max(1, (earliest + task.effort) - due_offset)
            return ConflictDetail(
                external_id=task.external_id,
                category=task.category,
                impact=task.impact,
                effort=task.effort,
                code="deadline_infeasible",
                hard_constraint="Strict SLA deadline",
                reason=f"Cannot finish before SLA deadline even on an empty compatible resource (short by {deficit} min).",
                recommendation=f"Extend SLA deadline by +{deficit} min, reduce effort, or disable strict SLA hard mode.",
            )

    best_rem = max(r.effective_capacity() - resource_used[r.code] for r in static_matches)
    deficit = max(1, task.effort - max(0, best_rem))
    bottlenecks = ", ".join(r.code for r in static_matches[:3])
    return ConflictDetail(
        external_id=task.external_id,
        category=task.category,
        impact=task.impact,
        effort=task.effort,
        code="capacity_exhausted",
        hard_constraint="Resource capacity / max load",
        reason=(
            f"Compatible resources ({bottlenecks}) lack {deficit} min of remaining capacity "
            f"(or reached max daily cases)."
        ),
        recommendation=f"Add +{deficit} min capacity to {bottlenecks} or defer lower-priority tasks.",
    )


def _finalize_result(
    solver: str,
    tasks: list[TaskSpec],
    active_resources: list[ResourceSpec],
    assignments: list[ScheduledAssignment],
    cycles: dict[str, list[str]],
    as_of: datetime,
    strict_sla: bool,
    elapsed_ms: float,
    solver_notes: dict | None = None,
) -> ResourcePlanResult:
    scheduled_ids = {a.task.external_id for a in assignments}
    scheduled_ends = {a.task.external_id: a.end_minute for a in assignments}
    all_task_ids = {t.external_id for t in tasks}

    resource_used = {r.code: 0 for r in active_resources}
    resource_counts = {r.code: 0 for r in active_resources}
    resource_cost = {r.code: 0.0 for r in active_resources}
    resource_impact = {r.code: 0 for r in active_resources}
    for a in assignments:
        resource_used[a.resource_code] += a.task.effort
        resource_counts[a.resource_code] += 1
        resource_cost[a.resource_code] += a.execution_cost
        resource_impact[a.resource_code] += a.task.impact

    unassigned = [t for t in tasks if t.external_id not in scheduled_ids]
    unassigned.sort(key=lambda t: (-t.impact, t.due_at, t.external_id))
    conflicts = [
        _diagnose_unassigned(
            t, active_resources, all_task_ids, scheduled_ends, cycles,
            resource_used, resource_counts, as_of, strict_sla,
        )
        for t in unassigned
    ]

    # Build concise deduplicated top recommendations.
    rec_counts: dict[str, int] = {}
    for c in conflicts:
        rec_counts[c.recommendation] = rec_counts.get(c.recommendation, 0) + 1
    recommendations = [rec for rec, _ in sorted(rec_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]]

    per_resource = []
    utils = []
    for r in active_resources:
        cap = r.effective_capacity()
        used = resource_used[r.code]
        util = round(100.0 * used / cap, 1) if cap > 0 else 0.0
        utils.append(util)
        per_resource.append({
            "code": r.code,
            "name": r.name,
            "team_code": r.team_code,
            "shift": r.shift_name,
            "skills": list(r.skills),
            "capacity_minutes": cap,
            "used_minutes": used,
            "remaining_minutes": max(0, cap - used),
            "utilization_pct": util,
            "cases_assigned": resource_counts[r.code],
            "impact": resource_impact[r.code],
            "cost": round(resource_cost[r.code], 2),
        })

    avg_util = round(sum(utils) / len(utils), 2) if utils else 0.0
    balance_std = round(sqrt(sum((u - avg_util) ** 2 for u in utils) / len(utils)), 2) if len(utils) > 1 else 0.0
    on_time_count = sum(1 for a in assignments if a.on_time)
    total_impact = sum(a.task.impact for a in assignments)
    total_cost = round(sum(a.execution_cost for a in assignments), 2)
    total_minutes = sum(a.task.effort for a in assignments)
    total_cap = sum(r.effective_capacity() for r in active_resources)
    sla_pct = round(100.0 * on_time_count / len(assignments), 2) if assignments else None
    mean_wait = (
        round(sum((a.start_at - a.task.created_at).total_seconds() / 60.0 for a in assignments) / len(assignments), 2)
        if assignments
        else None
    )

    metrics = {
        "total_tasks": len(tasks),
        "scheduled": len(assignments),
        "unassigned": len(unassigned),
        "on_time": on_time_count,
        "late": len(assignments) - on_time_count,
        "sla_met_pct": sla_pct,
        "total_impact": total_impact,
        "total_cost": total_cost,
        "total_minutes": total_minutes,
        "total_capacity_minutes": total_cap,
        "utilization_pct": round(100.0 * total_minutes / total_cap, 2) if total_cap else 0.0,
        "avg_resource_utilization_pct": avg_util,
        "load_balance_stddev": balance_std,
        "mean_wait_minutes": mean_wait,
        "conflict_count": len(conflicts),
    }
    assignments.sort(key=lambda a: (a.start_minute, a.resource_code, a.task.external_id))

    return ResourcePlanResult(
        solver=solver,
        solver_label=SOLVER_CHOICES.get(solver, solver),
        strict_sla=strict_sla,
        feasible_all=len(unassigned) == 0,
        hard_violations=0,
        assignments=assignments,
        conflicts=conflicts,
        recommendations=recommendations,
        per_resource=per_resource,
        metrics=metrics,
        elapsed_ms=elapsed_ms,
        solver_notes=solver_notes or {},
    )


def _dispatch_ordered(
    ordered_tasks: list[TaskSpec],
    active_resources: list[ResourceSpec],
    as_of: datetime,
    strict_sla: bool,
    weights: SoftWeights,
    mode: str,
) -> list[ScheduledAssignment]:
    """Dependency-respecting greedy dispatch onto compatible resources."""
    by_id = {t.external_id: t for t in ordered_tasks}
    rank_pos = {t.external_id: idx for idx, t in enumerate(ordered_tasks)}
    remaining = list(ordered_tasks)

    occupied: dict[str, list[tuple[int, int]]] = {r.code: [] for r in active_resources}
    used: dict[str, int] = {r.code: 0 for r in active_resources}
    counts: dict[str, int] = {r.code: 0 for r in active_resources}
    scheduled_ends: dict[str, int] = {}
    assignments: list[ScheduledAssignment] = []

    # Iteratively dispatch tasks whose dependencies are satisfied, preserving priority order.
    progress = True
    while progress and remaining:
        progress = False
        next_remaining = []
        for task in remaining:
            if any(dep not in scheduled_ends for dep in task.dependencies):
                if any(dep not in by_id for dep in task.dependencies):
                    continue  # Missing dependency can never be satisfied.
                next_remaining.append(task)
                continue

            dep_ready = max((scheduled_ends[d] for d in task.dependencies), default=0)
            earliest = max(task.earliest_start_minute, dep_ready)
            due_offset = _due_offset_minutes(task, as_of)
            latest = min(task.latest_finish_minute, due_offset) if strict_sla else task.latest_finish_minute

            avg_util = (
                sum(used[r.code] / max(1, r.effective_capacity()) for r in active_resources) / len(active_resources)
                if active_resources
                else 0.0
            )
            best_choice = None
            for res in active_resources:
                if not res.can_handle_static(task):
                    continue
                slot = _find_earliest_slot(
                    res, occupied[res.code], used[res.code], counts[res.code],
                    task.effort, earliest, latest,
                )
                if slot is None:
                    continue
                start_m, end_m = slot
                soft_score, exec_cost, on_time = _compute_soft_score(
                    task, res, end_m, as_of, used[res.code], avg_util, weights
                )
                if mode == "fifo":
                    key = (end_m, used[res.code], res.code)
                    better = best_choice is None or key < best_choice[0]
                else:
                    key = (soft_score, -end_m, -used[res.code], res.code)
                    better = best_choice is None or key > best_choice[0]
                if better:
                    best_choice = (key, res, start_m, end_m, soft_score, exec_cost, on_time)

            if best_choice is not None:
                _k, res, start_m, end_m, soft_score, exec_cost, on_time = best_choice
                occupied[res.code].append((start_m, end_m))
                used[res.code] += task.effort
                counts[res.code] += 1
                scheduled_ends[task.external_id] = end_m
                margin = round(due_offset - end_m, 1)
                reason = (
                    f"{mode.upper()} rank #{rank_pos[task.external_id] + 1} -> {res.code} "
                    f"({start_m}..{end_m}m, {'on-time' if on_time else 'late'} {margin:+.0f}m, score {soft_score:.2f})"
                )
                assignments.append(
                    ScheduledAssignment(
                        task=task,
                        resource_code=res.code,
                        resource_name=res.name,
                        team_code=res.team_code,
                        start_minute=start_m,
                        end_minute=end_m,
                        start_at=as_of + start_m * MINUTE,
                        completed_at=as_of + end_m * MINUTE,
                        on_time=on_time,
                        sla_margin_minutes=margin,
                        execution_cost=exec_cost,
                        soft_score=soft_score,
                        reason=reason,
                    )
                )
                progress = True
            else:
                next_remaining.append(task)
        remaining = next_remaining
    return assignments


def _objective_tuple(assignments: list[ScheduledAssignment], active_resources: list[ResourceSpec], weights: SoftWeights):
    total_impact = sum(a.task.impact for a in assignments)
    on_time = sum(1 for a in assignments if a.on_time)
    total_cost = sum(a.execution_cost for a in assignments)
    used_map = {r.code: 0 for r in active_resources}
    for a in assignments:
        used_map[a.resource_code] += a.task.effort
    utils = [used_map[r.code] / max(1, r.effective_capacity()) for r in active_resources]
    avg_u = sum(utils) / len(utils) if utils else 0.0
    std_u = sqrt(sum((u - avg_u) ** 2 for u in utils) / len(utils)) if len(utils) > 1 else 0.0
    composite = (
        total_impact * weights.impact
        + on_time * 35.0 * weights.sla
        - std_u * 40.0 * weights.balance
        - total_cost * 0.05 * weights.cost
    )
    return round(composite, 4), on_time, total_impact, -sum(a.task.effort for a in assignments)


def _solve_exact_bnb(
    topo_tasks: list[TaskSpec],
    active_resources: list[ResourceSpec],
    as_of: datetime,
    strict_sla: bool,
    weights: SoftWeights,
) -> tuple[list[ScheduledAssignment], dict]:
    """Exact Branch-and-Bound for small/medium multi-resource constrained scheduling."""
    n = len(topo_tasks)
    if n == 0 or not active_resources:
        return [], {"exact_optimal": True, "nodes_explored": 0}

    # Precompute topological suffix upper bound on composite score.
    per_task_ub = [
        t.impact * weights.impact + 35.0 * weights.sla
        for t in topo_tasks
    ]
    suffix_ub = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix_ub[i] = suffix_ub[i + 1] + per_task_ub[i]

    occupied: dict[str, list[tuple[int, int]]] = {r.code: [] for r in active_resources}
    used: dict[str, int] = {r.code: 0 for r in active_resources}
    counts: dict[str, int] = {r.code: 0 for r in active_resources}
    scheduled_ends: dict[str, int] = {}
    chosen: list[ScheduledAssignment] = []

    best_obj = (-1e18, -1, -1, 0)
    best_assignments: list[ScheduledAssignment] = []
    nodes = 0
    capped = False

    def search(idx: int, cur_impact: float, cur_on_time: int, cur_cost: float):
        nonlocal best_obj, best_assignments, nodes, capped
        nodes += 1
        if nodes > EXACT_NODE_LIMIT:
            capped = True
            return
        if idx == n:
            obj = _objective_tuple(chosen, active_resources, weights)
            if obj > best_obj:
                best_obj = obj
                best_assignments = list(chosen)
            return

        # Sound upper bound check (ignores negative balance/cost penalties so bound never underestimates).
        optimistic = cur_impact * weights.impact + cur_on_time * 35.0 * weights.sla + suffix_ub[idx]
        if optimistic < best_obj[0] - 1e-6:
            return

        task = topo_tasks[idx]
        deps_ok = all(d in scheduled_ends for d in task.dependencies)
        if deps_ok:
            dep_ready = max((scheduled_ends[d] for d in task.dependencies), default=0)
            earliest = max(task.earliest_start_minute, dep_ready)
            due_offset = _due_offset_minutes(task, as_of)
            latest = min(task.latest_finish_minute, due_offset) if strict_sla else task.latest_finish_minute
            avg_util = sum(used[r.code] / max(1, r.effective_capacity()) for r in active_resources) / len(active_resources)

            for res in active_resources:
                if not res.can_handle_static(task):
                    continue
                slot = _find_earliest_slot(
                    res, occupied[res.code], used[res.code], counts[res.code],
                    task.effort, earliest, latest,
                )
                if slot is None:
                    continue
                start_m, end_m = slot
                soft_score, exec_cost, on_time = _compute_soft_score(
                    task, res, end_m, as_of, used[res.code], avg_util, weights
                )
                margin = round(due_offset - end_m, 1)
                assignment = ScheduledAssignment(
                    task=task,
                    resource_code=res.code,
                    resource_name=res.name,
                    team_code=res.team_code,
                    start_minute=start_m,
                    end_minute=end_m,
                    start_at=as_of + start_m * MINUTE,
                    completed_at=as_of + end_m * MINUTE,
                    on_time=on_time,
                    sla_margin_minutes=margin,
                    execution_cost=exec_cost,
                    soft_score=soft_score,
                    reason=f"Exact B&B -> {res.code} ({start_m}..{end_m}m, {'on-time' if on_time else 'late'} {margin:+.0f}m)",
                )
                occupied[res.code].append((start_m, end_m))
                used[res.code] += task.effort
                counts[res.code] += 1
                scheduled_ends[task.external_id] = end_m
                chosen.append(assignment)

                search(idx + 1, cur_impact + task.impact, cur_on_time + (1 if on_time else 0), cur_cost + exec_cost)

                chosen.pop()
                del scheduled_ends[task.external_id]
                counts[res.code] -= 1
                used[res.code] -= task.effort
                occupied[res.code].pop()
                if capped:
                    return

        search(idx + 1, cur_impact, cur_on_time, cur_cost)

    search(0, 0.0, 0, 0.0)
    return best_assignments, {"exact_optimal": not capped, "nodes_explored": nodes, "node_limit_hit": capped}


def _solve_heuristic_ls(
    topo_tasks: list[TaskSpec],
    active_resources: list[ResourceSpec],
    as_of: datetime,
    strict_sla: bool,
    weights: SoftWeights,
) -> tuple[list[ScheduledAssignment], dict]:
    """Scalable multi-start constructive heuristic + deterministic local-search swap improvement."""
    if not topo_tasks or not active_resources:
        return [], {"candidates_evaluated": 0, "local_search_improvements": 0}

    # Build 3 complementary domain orderings and pick the best feasible schedule.
    orderings = [
        sorted(topo_tasks, key=lambda t: (-(t.impact / max(1, t.effort)), t.due_at, t.external_id)),
        sorted(topo_tasks, key=lambda t: (t.due_at, -t.impact, t.effort, t.external_id)),
        sorted(
            topo_tasks,
            key=lambda t: (
                0 if (_due_offset_minutes(t, as_of) - t.effort) >= 0 else 1,
                _due_offset_minutes(t, as_of) - t.effort,
                -(t.impact / max(1, t.effort)),
                t.external_id,
            ),
        ),
    ]

    best_assign: list[ScheduledAssignment] = []
    best_obj = (-1e18, -1, -1, 0)
    for idx, order in enumerate(orderings):
        cand = _dispatch_ordered(order, active_resources, as_of, strict_sla, weights, f"heuristic-{idx + 1}")
        obj = _objective_tuple(cand, active_resources, weights)
        if obj > best_obj:
            best_obj = obj
            best_assign = cand

    # Local search: try promoting top unassigned tasks by swapping out lowest-density leaf tasks.
    improvements = 0
    dependents_map: dict[str, set[str]] = {t.external_id: set() for t in topo_tasks}
    for t in topo_tasks:
        for d in t.dependencies:
            if d in dependents_map:
                dependents_map[d].add(t.external_id)

    scheduled_ids = {a.task.external_id for a in best_assign}
    unassigned = sorted(
        [t for t in topo_tasks if t.external_id not in scheduled_ids],
        key=lambda t: (-t.impact, t.due_at, t.external_id),
    )[:15]
    if unassigned and best_assign:
        base_order = [a.task for a in best_assign]
        for candidate_task in unassigned:
            if any(d not in scheduled_ids for d in candidate_task.dependencies):
                continue
            # Try promoting candidate_task ahead of lowest-impact non-prerequisite scheduled tasks.
            victims = sorted(
                [a.task for a in best_assign if not (dependents_map[a.task.external_id] & scheduled_ids)],
                key=lambda t: (t.impact / max(1, t.effort), t.impact, t.external_id),
            )[:4]
            for victim in victims:
                trial_order = [candidate_task] + [t for t in base_order if t.external_id != victim.external_id] + [victim]
                trial = _dispatch_ordered(trial_order, active_resources, as_of, strict_sla, weights, "heuristic-ls")
                trial_obj = _objective_tuple(trial, active_resources, weights)
                if trial_obj > best_obj:
                    best_obj = trial_obj
                    best_assign = trial
                    scheduled_ids = {a.task.external_id for a in best_assign}
                    base_order = [a.task for a in best_assign]
                    improvements += 1
                    break

    return best_assign, {"candidates_evaluated": len(orderings), "local_search_improvements": improvements}


def plan_with_resources(
    tasks: list[TaskSpec],
    resources: list[ResourceSpec],
    *,
    as_of: datetime,
    solver: str = "sla_aware",
    strict_sla: bool = False,
    soft_weights: SoftWeights | None = None,
    allow_fallback: bool = True,
) -> ResourcePlanResult:
    """Plan tasks onto resources using the selected policy/solver while enforcing all hard constraints."""
    if solver not in SOLVER_CHOICES:
        raise ValueError(f"Unsupported resource solver: {solver}")

    weights = soft_weights or SoftWeights()
    started = perf_counter()
    active_resources = sorted(
        [r for r in resources if r.is_available_on(as_of)],
        key=lambda r: (r.code,),
    )
    topo_tasks, cycles = _detect_dependency_cycles(tasks)
    notes: dict = {}

    if solver in {"fifo", "weighted", "sla_aware"}:
        policy = {"fifo": FIFO, "weighted": WEIGHTED, "sla_aware": SLA_AWARE}[solver]
        by_id = {t.external_id: t for t in topo_tasks}
        # Rank eligible tasks using existing DecisionOps policy engine (exact reuse!).
        ranked = rank([t.to_case_input() for t in topo_tasks], policy, as_of)
        ordered = [by_id[item.case.external_id] for item in ranked if item.case.external_id in by_id]
        # Include any future-dated tasks after ranked ones in deterministic order if created_at > as_of.
        seen = {t.external_id for t in ordered}
        ordered.extend(t for t in topo_tasks if t.external_id not in seen)
        assignments = _dispatch_ordered(ordered, active_resources, as_of, strict_sla, weights, solver)
    elif solver == "exact_bnb":
        if len(topo_tasks) <= EXACT_MAX_TASKS and len(active_resources) <= EXACT_MAX_RESOURCES:
            assignments, notes = _solve_exact_bnb(topo_tasks, active_resources, as_of, strict_sla, weights)
        elif allow_fallback:
            assignments, notes = _solve_heuristic_ls(topo_tasks, active_resources, as_of, strict_sla, weights)
            notes["fallback_from"] = "exact_bnb"
            notes["fallback_reason"] = (
                f"Instance ({len(topo_tasks)} tasks × {len(active_resources)} resources) exceeds exact B&B "
                f"limits ({EXACT_MAX_TASKS} × {EXACT_MAX_RESOURCES}); switched cleanly to Heuristic + Local Search."
            )
        else:
            raise ValueError(f"Exact B&B supports up to {EXACT_MAX_TASKS} tasks and {EXACT_MAX_RESOURCES} resources.")
    elif solver == "heuristic_ls":
        assignments, notes = _solve_heuristic_ls(topo_tasks, active_resources, as_of, strict_sla, weights)
    else:  # cpsat
        avail = cpsat_availability()
        if avail["available"]:
            raw = solve_with_cpsat(
                topo_tasks, active_resources, as_of=as_of, strict_sla=strict_sla, soft_weights=weights
            )
            res_map = {r.code: r for r in active_resources}
            assignments = []
            for ti, r_code, start_m, end_m in raw["assignments"]:
                task = topo_tasks[ti]
                res = res_map[r_code]
                due_offset = _due_offset_minutes(task, as_of)
                on_time = end_m <= due_offset
                exec_cost = round(res.hourly_cost * (task.effort / 60.0) + task.cost, 2)
                assignments.append(
                    ScheduledAssignment(
                        task=task,
                        resource_code=res.code,
                        resource_name=res.name,
                        team_code=res.team_code,
                        start_minute=start_m,
                        end_minute=end_m,
                        start_at=as_of + start_m * MINUTE,
                        completed_at=as_of + end_m * MINUTE,
                        on_time=on_time,
                        sla_margin_minutes=round(due_offset - end_m, 1),
                        execution_cost=exec_cost,
                        soft_score=0.0,
                        reason=f"CP-SAT ({raw['status']}) -> {res.code} ({start_m}..{end_m}m)",
                    )
                )
            notes = {"cpsat_status": raw["status"], "available": True}
        elif allow_fallback:
            assignments, notes = _solve_heuristic_ls(topo_tasks, active_resources, as_of, strict_sla, weights)
            notes["available"] = False
            notes["fallback_from"] = "cpsat"
            notes["fallback_reason"] = avail["reason"]
        else:
            raise RuntimeError(avail["reason"])

    elapsed_ms = round((perf_counter() - started) * 1000.0, 3)
    return _finalize_result(
        solver, tasks, active_resources, assignments, cycles, as_of, strict_sla, elapsed_ms, notes
    )


def compare_resource_solvers(
    tasks: list[TaskSpec],
    resources: list[ResourceSpec],
    *,
    as_of: datetime,
    solvers: tuple[str, ...] = ("fifo", "weighted", "sla_aware", "exact_bnb", "heuristic_ls"),
    strict_sla: bool = False,
    soft_weights: SoftWeights | None = None,
) -> dict:
    """Run all selected policies/solvers on identical inputs for transparent comparison."""
    rows = []
    plans = {}
    for key in solvers:
        res = plan_with_resources(
            tasks, resources, as_of=as_of, solver=key, strict_sla=strict_sla, soft_weights=soft_weights, allow_fallback=True
        )
        plans[key] = res
        rows.append({
            "solver": key,
            "label": res.solver_label,
            "feasible_all": res.feasible_all,
            "hard_violations": res.hard_violations,
            "elapsed_ms": res.elapsed_ms,
            "fallback_from": res.solver_notes.get("fallback_from"),
            "notes": res.solver_notes,
            **res.metrics,
        })
    return {
        "cpsat": cpsat_availability(),
        "strict_sla": strict_sla,
        "rows": rows,
        "plans": plans,
    }


def generate_conflict_alternatives(
    tasks: list[TaskSpec],
    resources: list[ResourceSpec],
    base_result: ResourcePlanResult,
    *,
    as_of: datetime,
    soft_weights: SoftWeights | None = None,
) -> list[dict]:
    """Compute explicitly labeled hypothetical alternatives without relaxing the primary plan."""
    if base_result.feasible_all or not base_result.conflicts:
        return []

    weights = soft_weights or SoftWeights()
    codes = {c.code for c in base_result.conflicts}
    base_sched = base_result.metrics["scheduled"]
    base_impact = base_result.metrics["total_impact"]
    base_cost = base_result.metrics["total_cost"]
    alternatives: list[dict] = []

    if base_result.strict_sla:
        alt = plan_with_resources(
            tasks,
            resources,
            as_of=as_of,
            solver=base_result.solver,
            strict_sla=False,
            soft_weights=weights,
            allow_fallback=True,
        )
        if alt.metrics["scheduled"] > base_sched:
            alternatives.append({
                "key": "soft_sla",
                "label": "Soft SLA preference mode",
                "change_applied": "Switch SLA deadlines from hard cutoff to weighted soft preference (late completions flagged explicitly).",
                "scheduled": alt.metrics["scheduled"],
                "scheduled_delta": alt.metrics["scheduled"] - base_sched,
                "unassigned": alt.metrics["unassigned"],
                "on_time": alt.metrics["on_time"],
                "late": alt.metrics["late"],
                "impact_delta": alt.metrics["total_impact"] - base_impact,
                "cost_delta": round(alt.metrics["total_cost"] - base_cost, 2),
                "feasible_all": alt.feasible_all,
            })

    if codes & {"capacity_exhausted", "shift_or_window_mismatch"}:
        extra_min = min(
            240,
            max(60, sum(c.effort for c in base_result.conflicts if c.code in {"capacity_exhausted", "shift_or_window_mismatch"})),
        )
        expanded_resources = [
            replace(
                r,
                daily_capacity_minutes=min(1440, r.daily_capacity_minutes + extra_min),
                shift_end_minute=min(1440, r.shift_end_minute + extra_min),
            )
            for r in resources
        ]
        alt = plan_with_resources(
            tasks,
            expanded_resources,
            as_of=as_of,
            solver=base_result.solver,
            strict_sla=base_result.strict_sla,
            soft_weights=weights,
            allow_fallback=True,
        )
        if alt.metrics["scheduled"] > base_sched:
            alternatives.append({
                "key": "overtime_capacity",
                "label": f"Add +{extra_min} min overtime shift",
                "change_applied": f"Extend active resource shifts and capacity by +{extra_min} min while keeping all skill and dependency rules strict.",
                "scheduled": alt.metrics["scheduled"],
                "scheduled_delta": alt.metrics["scheduled"] - base_sched,
                "unassigned": alt.metrics["unassigned"],
                "on_time": alt.metrics["on_time"],
                "late": alt.metrics["late"],
                "impact_delta": alt.metrics["total_impact"] - base_impact,
                "cost_delta": round(alt.metrics["total_cost"] - base_cost, 2),
                "feasible_all": alt.feasible_all,
            })

    if "no_matching_skills" in codes and resources:
        active_skills = {s for r in resources if r.is_active and r.available for s in r.skills}
        missing_skills: set[str] = set()
        task_map = {t.external_id: t for t in tasks}
        for c in base_result.conflicts:
            if c.code == "no_matching_skills" and c.external_id in task_map:
                missing_skills.update(set(task_map[c.external_id].required_skills) - active_skills)
        if missing_skills:
            # Cross-train the least-loaded active resource in the hypothetical proposal.
            util_order = sorted(base_result.per_resource, key=lambda r: (r["utilization_pct"], r["code"]))
            target_code = util_order[0]["code"] if util_order else resources[0].code
            cross_trained = [
                replace(r, skills=tuple(sorted(set(r.skills) | missing_skills))) if r.code == target_code else r
                for r in resources
            ]
            alt = plan_with_resources(
                tasks,
                cross_trained,
                as_of=as_of,
                solver=base_result.solver,
                strict_sla=base_result.strict_sla,
                soft_weights=weights,
                allow_fallback=True,
            )
            if alt.metrics["scheduled"] > base_sched:
                skill_list = ", ".join(sorted(missing_skills))
                alternatives.append({
                    "key": "cross_train_skill",
                    "label": f"Cross-train {target_code} ({skill_list})",
                    "change_applied": f"Grant skill(s) [{skill_list}] to {target_code} without relaxing capacity or dependency rules.",
                    "scheduled": alt.metrics["scheduled"],
                    "scheduled_delta": alt.metrics["scheduled"] - base_sched,
                    "unassigned": alt.metrics["unassigned"],
                    "on_time": alt.metrics["on_time"],
                    "late": alt.metrics["late"],
                    "impact_delta": alt.metrics["total_impact"] - base_impact,
                    "cost_delta": round(alt.metrics["total_cost"] - base_cost, 2),
                    "feasible_all": alt.feasible_all,
                })

    return alternatives[:3]


def build_resource_timeline(plan: ResourcePlanResult, resources: list[ResourceSpec]) -> dict:
    """Build normalized per-resource visual timeline bars for shift, blackouts, and scheduled tasks."""
    res_map = {r.code: r for r in resources}
    active_specs = [res_map[row["code"]] for row in plan.per_resource if row["code"] in res_map]
    if not active_specs:
        return {"min_minute": 0, "max_minute": 480, "span_minutes": 480, "rows": []}

    min_m = min(r.shift_start_minute for r in active_specs)
    max_m = max(r.shift_end_minute for r in active_specs)
    span = max(60, max_m - min_m)

    by_res: dict[str, list[ScheduledAssignment]] = {r.code: [] for r in active_specs}
    for a in plan.assignments:
        if a.resource_code in by_res:
            by_res[a.resource_code].append(a)

    rows = []
    for row in plan.per_resource:
        spec = res_map.get(row["code"])
        if spec is None:
            continue
        items = sorted(by_res.get(spec.code, []), key=lambda a: a.start_minute)
        blocks = []
        for a in items:
            left = round(100.0 * (a.start_minute - min_m) / span, 2)
            width = round(max(2.0, 100.0 * (a.end_minute - a.start_minute) / span), 2)
            svg_x = int(round(1000.0 * (a.start_minute - min_m) / span))
            svg_w = max(14, int(round(1000.0 * (a.end_minute - a.start_minute) / span)))
            blocks.append({
                "external_id": a.task.external_id,
                "category": a.task.category,
                "start_minute": a.start_minute,
                "end_minute": a.end_minute,
                "effort": a.task.effort,
                "impact": a.task.impact,
                "on_time": a.on_time,
                "sla_margin_minutes": a.sla_margin_minutes,
                "left_pct": left,
                "width_pct": min(100.0 - left, width),
                "svg_x": max(0, min(986, svg_x)),
                "svg_w": min(1000 - max(0, svg_x), svg_w),
                "reason": a.reason,
            })
        blackouts = []
        for b_start, b_end in spec.unavailable_windows:
            clamped_s = max(min_m, b_start)
            clamped_e = min(max_m, b_end)
            if clamped_e > clamped_s:
                left = round(100.0 * (clamped_s - min_m) / span, 2)
                width = round(max(1.5, 100.0 * (clamped_e - clamped_s) / span), 2)
                svg_x = int(round(1000.0 * (clamped_s - min_m) / span))
                svg_w = max(10, int(round(1000.0 * (clamped_e - clamped_s) / span)))
                blackouts.append({
                    "start_minute": clamped_s,
                    "end_minute": clamped_e,
                    "left_pct": left,
                    "width_pct": width,
                    "svg_x": max(0, min(990, svg_x)),
                    "svg_w": min(1000 - max(0, svg_x), svg_w),
                })
        rows.append({
            "code": spec.code,
            "name": spec.name,
            "shift": spec.shift_name,
            "shift_start": spec.shift_start_minute,
            "shift_end": spec.shift_end_minute,
            "utilization_pct": row["utilization_pct"],
            "blocks": blocks,
            "blackouts": blackouts,
        })
    return {
        "min_minute": min_m,
        "max_minute": max_m,
        "span_minutes": span,
        "rows": rows,
    }
