"""Scenario & simulation laboratory for operational planning stress tests."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import math
from random import Random
from statistics import mean

from .resource_planner import (
    MINUTE,
    ResourcePlanResult,
    ResourceSpec,
    SoftWeights,
    TaskSpec,
    plan_with_resources,
)

SUPPORTED_DISTRIBUTIONS = ("lognormal", "gamma", "triangular", "uniform")


@dataclass(frozen=True)
class ScenarioConfig:
    name: str = "What-If Scenario"
    solver: str = "sla_aware"
    capacity_scale: float = 1.0
    disabled_resources: tuple[str, ...] = ()
    shift_delta_minutes: int = 0
    duration_multiplier: float = 1.0
    deadline_shift_minutes: int = 0
    priority_boost_category: str = ""
    priority_boost_points: int = 15
    cost_multiplier: float = 1.0
    strict_sla: bool = False
    enforce_skills: bool = True
    inject_burst_count: int = 0
    inject_burst_effort: int = 45
    inject_burst_impact: int = 85
    inject_burst_sla_minutes: int = 240
    inject_burst_category: str = "incident_burst"
    inject_burst_skills: tuple[str, ...] = ()
    custom_new_tasks: tuple[dict, ...] = ()
    soft_weights: SoftWeights = field(default_factory=SoftWeights)


def apply_scenario_perturbations(
    tasks: list[TaskSpec],
    resources: list[ResourceSpec],
    *,
    as_of: datetime,
    scenario: ScenarioConfig,
) -> tuple[list[TaskSpec], list[ResourceSpec]]:
    """Produce perturbed copies of tasks and resources without mutating originals."""
    disabled = set(scenario.disabled_resources)
    cap_scale = max(0.1, min(3.0, float(scenario.capacity_scale)))
    dur_mult = max(0.25, min(3.0, float(scenario.duration_multiplier)))
    cost_mult = max(0.1, min(5.0, float(scenario.cost_multiplier)))

    perturbed_resources: list[ResourceSpec] = []
    for res in resources:
        if res.code in disabled:
            perturbed_resources.append(replace(res, available=False))
            continue
        new_end = max(res.shift_start_minute + 15, min(1440, res.shift_end_minute + int(scenario.shift_delta_minutes)))
        new_cap = max(15, min(1440, int(round(res.daily_capacity_minutes * cap_scale))))
        perturbed_resources.append(
            replace(
                res,
                shift_end_minute=new_end,
                daily_capacity_minutes=new_cap,
                hourly_cost=round(res.hourly_cost * cost_mult, 2),
            )
        )

    perturbed_tasks: list[TaskSpec] = []
    for task in tasks:
        new_effort = max(1, min(1440, int(round(task.effort * dur_mult))))
        new_due = task.due_at + int(scenario.deadline_shift_minutes) * MINUTE
        if new_due < task.created_at:
            new_due = task.created_at
        new_impact = task.impact
        if scenario.priority_boost_category and task.category.lower() == scenario.priority_boost_category.lower():
            new_impact = max(0, min(100, task.impact + int(scenario.priority_boost_points)))
        new_skills = task.required_skills if scenario.enforce_skills else ()
        perturbed_tasks.append(
            replace(
                task,
                effort=new_effort,
                due_at=new_due,
                impact=new_impact,
                cost=round(task.cost * cost_mult, 2),
                required_skills=new_skills,
            )
        )

    # Inject synthetic burst tasks if requested.
    burst_n = max(0, min(50, int(scenario.inject_burst_count)))
    for i in range(1, burst_n + 1):
        effort = max(5, min(480, int(scenario.inject_burst_effort)))
        impact = max(1, min(100, int(scenario.inject_burst_impact)))
        sla_min = max(15, int(scenario.inject_burst_sla_minutes))
        perturbed_tasks.append(
            TaskSpec(
                external_id=f"SCENARIO-BURST-{i:03d}",
                category=scenario.inject_burst_category or "incident_burst",
                created_at=as_of,
                due_at=as_of + sla_min * MINUTE,
                impact=impact,
                effort=effort,
                work_type="incident",
                priority="high",
                cost=round(25.0 * cost_mult, 2),
                required_skills=scenario.inject_burst_skills if scenario.enforce_skills else (),
            )
        )

    # Inject explicit ad-hoc tasks if provided.
    for idx, spec in enumerate(scenario.custom_new_tasks[:25], start=1):
        ext_id = str(spec.get("external_id") or f"SCENARIO-CUSTOM-{idx:03d}")[:80]
        effort = max(1, min(1440, int(spec.get("effort", 30))))
        impact = max(0, min(100, int(spec.get("impact", 70))))
        sla_min = max(15, int(spec.get("sla_minutes", 240)))
        skills = tuple(str(s).strip().lower() for s in (spec.get("required_skills") or []) if str(s).strip())
        perturbed_tasks.append(
            TaskSpec(
                external_id=ext_id,
                category=str(spec.get("category") or "ad_hoc")[:60],
                created_at=as_of,
                due_at=as_of + sla_min * MINUTE,
                impact=impact,
                effort=effort,
                work_type=str(spec.get("work_type") or "incident")[:40],
                priority=str(spec.get("priority") or "high")[:16],
                cost=round(float(spec.get("cost", 0.0)) * cost_mult, 2),
                required_skills=skills if scenario.enforce_skills else (),
            )
        )

    return perturbed_tasks, perturbed_resources


def _compute_plan_diff(baseline: ResourcePlanResult, scenario_plan: ResourcePlanResult) -> dict:
    base_map = {a.task.external_id: a for a in baseline.assignments}
    scen_map = {a.task.external_id: a for a in scenario_plan.assignments}
    base_conflicts = {c.external_id: c for c in baseline.conflicts}
    scen_conflicts = {c.external_id: c for c in scenario_plan.conflicts}

    added = []
    removed = []
    reassigned = []
    unchanged_same_resource = 0

    all_ids = sorted(set(base_map) | set(scen_map))
    for tid in all_ids:
        b = base_map.get(tid)
        s = scen_map.get(tid)
        if b is None and s is not None:
            added.append({
                "external_id": tid,
                "resource_code": s.resource_code,
                "impact": s.task.impact,
                "effort": s.task.effort,
                "on_time": s.on_time,
                "reason": s.reason,
                "previous_conflict": base_conflicts[tid].reason if tid in base_conflicts else "Newly arrived in scenario",
            })
        elif b is not None and s is None:
            removed.append({
                "external_id": tid,
                "previous_resource": b.resource_code,
                "impact": b.task.impact,
                "effort": b.task.effort,
                "conflict_code": scen_conflicts[tid].code if tid in scen_conflicts else "displaced",
                "reason": scen_conflicts[tid].reason if tid in scen_conflicts else "Displaced under scenario conditions.",
                "recommendation": scen_conflicts[tid].recommendation if tid in scen_conflicts else "",
            })
        elif b is not None and s is not None:
            if b.resource_code != s.resource_code or abs(b.start_minute - s.start_minute) >= 15:
                reassigned.append({
                    "external_id": tid,
                    "from_resource": b.resource_code,
                    "to_resource": s.resource_code,
                    "start_delta_min": s.start_minute - b.start_minute,
                    "on_time_before": b.on_time,
                    "on_time_after": s.on_time,
                })
            if b.resource_code == s.resource_code:
                unchanged_same_resource += 1

    union_count = len(all_ids)
    stability_pct = round(100.0 * unchanged_same_resource / union_count, 1) if union_count else 100.0
    retention_pct = round(100.0 * len(set(base_map) & set(scen_map)) / len(base_map), 1) if base_map else 100.0

    base_res = {r["code"]: r for r in baseline.per_resource}
    scen_res = {r["code"]: r for r in scenario_plan.per_resource}
    resource_diff = []
    for code in sorted(set(base_res) | set(scen_res)):
        br = base_res.get(code)
        sr = scen_res.get(code)
        resource_diff.append({
            "code": code,
            "name": (sr or br)["name"],
            "baseline_util_pct": br["utilization_pct"] if br else 0.0,
            "scenario_util_pct": sr["utilization_pct"] if sr else 0.0,
            "util_delta_pct": round((sr["utilization_pct"] if sr else 0.0) - (br["utilization_pct"] if br else 0.0), 1),
            "baseline_cases": br["cases_assigned"] if br else 0,
            "scenario_cases": sr["cases_assigned"] if sr else 0,
            "offline_in_scenario": sr is None,
        })

    return {
        "plan_stability_pct": stability_pct,
        "retention_pct": retention_pct,
        "added_count": len(added),
        "removed_count": len(removed),
        "reassigned_count": len(reassigned),
        "added": added[:25],
        "removed": removed[:25],
        "reassigned": reassigned[:25],
        "resource_diff": resource_diff,
    }


def _sample_duration(rng: Random, planned: float, distribution: str, cv: float) -> float:
    """Sample positive task duration under the requested probability distribution."""
    mean_val = max(1.0, float(planned))
    cv_clamped = max(0.02, min(1.2, float(cv)))
    if distribution == "gamma":
        shape = 1.0 / (cv_clamped * cv_clamped)
        scale = mean_val / shape
        return max(1.0, rng.gammavariate(shape, scale))
    if distribution == "triangular":
        spread = mean_val * cv_clamped * math.sqrt(6.0)
        low = max(1.0, mean_val - spread * 0.7)
        high = mean_val + spread * 1.3
        return max(1.0, rng.triangular(low, high, mean_val))
    if distribution == "uniform":
        half_width = mean_val * cv_clamped * math.sqrt(3.0)
        low = max(1.0, mean_val - half_width)
        high = mean_val + half_width
        return max(1.0, rng.uniform(low, high))
    # Default: lognormal matching mean_val and cv
    sigma2 = math.log(1.0 + cv_clamped * cv_clamped)
    sigma = math.sqrt(sigma2)
    mu = math.log(mean_val) - 0.5 * sigma2
    return max(1.0, rng.lognormvariate(mu, sigma))


def _sample_poisson(rng: Random, lam: float) -> int:
    if lam <= 0:
        return 0
    limit = math.exp(-min(lam, 30.0))
    k = 0
    prod = 1.0
    while prod > limit:
        k += 1
        prod *= rng.random()
    return max(0, k - 1)


def _nearest_rank(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    idx = max(0, min(len(values) - 1, math.ceil(len(values) * pct) - 1))
    return values[idx]


def distribution_stress_test(
    plan: ResourcePlanResult,
    *,
    as_of: datetime,
    distribution: str = "lognormal",
    cv: float = 0.25,
    arrival_rate_per_hour: float = 0.0,
    arrival_mean_minutes: float = 35.0,
    trials: int = 200,
    seed: int = 42,
) -> dict:
    """Monte Carlo stress test under configurable duration & Poisson arrival distributions."""
    dist = distribution if distribution in SUPPORTED_DISTRIBUTIONS else "lognormal"
    if not plan.assignments or trials <= 0:
        return {
            "distribution": dist,
            "cv": cv,
            "arrival_rate_per_hour": arrival_rate_per_hour,
            "trials": trials,
            "seed": seed,
            "fits_capacity_prob_pct": 100.0,
            "p50_minutes": 0.0,
            "p90_minutes": 0.0,
            "p95_minutes": 0.0,
            "expected_on_time": 0.0,
            "p10_on_time": 0,
            "mean_extra_arrivals": 0.0,
            "warning": "Monte Carlo intervals reflect simulated uncertainty assumptions, not guaranteed forecasts.",
        }

    rng = Random(seed)
    res_caps = {r["code"]: r["capacity_minutes"] for r in plan.per_resource}
    by_res: dict[str, list] = {}
    for a in plan.assignments:
        by_res.setdefault(a.resource_code, []).append(a)
    for items in by_res.values():
        items.sort(key=lambda a: a.start_minute)

    total_cap = sum(res_caps.values())
    horizon_hours = max(1.0, (max(a.end_minute for a in plan.assignments) / 60.0))
    totals = []
    on_times = []
    arrivals_seen = []
    all_fit = 0

    for _ in range(trials):
        total_min = 0.0
        on_time = 0
        trial_ok = True
        for r_code, items in by_res.items():
            elapsed = 0.0
            for a in items:
                dur = _sample_duration(rng, a.task.effort, dist, cv)
                elapsed += dur
                due_min = (a.task.due_at - as_of).total_seconds() / 60.0
                if a.start_minute + elapsed - (elapsed - dur) <= due_min and elapsed <= due_min:
                    on_time += 1
            if elapsed > res_caps.get(r_code, total_cap):
                trial_ok = False
            total_min += elapsed

        extra_arrivals = _sample_poisson(rng, arrival_rate_per_hour * horizon_hours)
        arrivals_seen.append(extra_arrivals)
        if extra_arrivals > 0:
            extra_load = sum(_sample_duration(rng, arrival_mean_minutes, dist, cv) for _ in range(extra_arrivals))
            total_min += extra_load
            if total_min > total_cap:
                trial_ok = False

        totals.append(total_min)
        on_times.append(on_time)
        if trial_ok:
            all_fit += 1

    totals.sort()
    on_times.sort()
    return {
        "distribution": dist,
        "cv": round(cv, 3),
        "arrival_rate_per_hour": round(arrival_rate_per_hour, 2),
        "trials": trials,
        "seed": seed,
        "fits_capacity_prob_pct": round(100.0 * all_fit / trials, 1),
        "p50_minutes": round(_nearest_rank(totals, 0.50), 1),
        "p90_minutes": round(_nearest_rank(totals, 0.90), 1),
        "p95_minutes": round(_nearest_rank(totals, 0.95), 1),
        "expected_on_time": round(mean(on_times), 1),
        "p10_on_time": int(_nearest_rank(on_times, 0.10)),
        "mean_extra_arrivals": round(mean(arrivals_seen), 2),
        "warning": "Monte Carlo quantiles are stress-test uncertainty intervals conditioned on model assumptions, not guaranteed predictions.",
    }


def run_scenario_comparison(
    tasks: list[TaskSpec],
    resources: list[ResourceSpec],
    *,
    as_of: datetime,
    scenario: ScenarioConfig,
    distribution: str = "lognormal",
    cv: float = 0.25,
    arrival_rate_per_hour: float = 0.0,
) -> dict:
    """Compare original baseline plan against perturbed scenario plan + sensitivity + risk."""
    baseline = plan_with_resources(
        tasks, resources, as_of=as_of, solver=scenario.solver, strict_sla=False, soft_weights=scenario.soft_weights
    )
    scen_tasks, scen_resources = apply_scenario_perturbations(tasks, resources, as_of=as_of, scenario=scenario)
    scen_plan = plan_with_resources(
        scen_tasks,
        scen_resources,
        as_of=as_of,
        solver=scenario.solver,
        strict_sla=scenario.strict_sla,
        soft_weights=scenario.soft_weights,
    )

    bm = baseline.metrics
    sm = scen_plan.metrics
    deltas = {
        "scheduled": sm["scheduled"] - bm["scheduled"],
        "unassigned": sm["unassigned"] - bm["unassigned"],
        "on_time": sm["on_time"] - bm["on_time"],
        "sla_met_pct": (
            round(sm["sla_met_pct"] - bm["sla_met_pct"], 2)
            if sm["sla_met_pct"] is not None and bm["sla_met_pct"] is not None
            else None
        ),
        "total_impact": sm["total_impact"] - bm["total_impact"],
        "total_cost": round(sm["total_cost"] - bm["total_cost"], 2),
        "utilization_pct": round(sm["utilization_pct"] - bm["utilization_pct"], 2),
        "load_balance_stddev": round(sm["load_balance_stddev"] - bm["load_balance_stddev"], 2),
    }

    # Duration sensitivity sweep on the scenario configuration.
    duration_sweep = []
    for mult in (0.8, 1.0, 1.2, 1.4):
        s_cfg = replace(scenario, duration_multiplier=round(scenario.duration_multiplier * mult, 2))
        st, sr = apply_scenario_perturbations(tasks, resources, as_of=as_of, scenario=s_cfg)
        sp = plan_with_resources(st, sr, as_of=as_of, solver=scenario.solver, strict_sla=scenario.strict_sla)
        duration_sweep.append({
            "duration_factor": mult,
            "effective_multiplier": s_cfg.duration_multiplier,
            "scheduled": sp.metrics["scheduled"],
            "on_time": sp.metrics["on_time"],
            "sla_met_pct": sp.metrics["sla_met_pct"],
            "total_impact": sp.metrics["total_impact"],
            "total_cost": sp.metrics["total_cost"],
            "utilization_pct": sp.metrics["utilization_pct"],
        })

    diff = _compute_plan_diff(baseline, scen_plan)
    risk = distribution_stress_test(
        scen_plan,
        as_of=as_of,
        distribution=distribution,
        cv=cv,
        arrival_rate_per_hour=arrival_rate_per_hour,
    )

    return {
        "scenario_name": scenario.name,
        "solver": scenario.solver,
        "baseline": baseline,
        "scenario": scen_plan,
        "deltas": deltas,
        "diff": diff,
        "duration_sweep": duration_sweep,
        "stress_test": risk,
    }
