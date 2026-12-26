"""Deterministic explainability, capacity sensitivity, and execution risk analytics."""
from datetime import timedelta
import math
from random import Random
from statistics import mean, stdev


from .day_planning import day_plans
from .decision import case_sla_status
from .models import WorkItem

DEFAULT_MEAN_RATIO = 1.0
DEFAULT_CV = 0.20
MIN_CATEGORY_SAMPLES = 3


def _nearest_rank(sorted_values, pct):
    if not sorted_values:
        return None
    index = max(0, min(len(sorted_values) - 1, math.ceil(len(sorted_values) * pct) - 1))
    return sorted_values[index]


def explain_day_plan(cases, plan, as_of, capacity, *, max_excluded=8):
    """Build deterministic solver-grounded explanations and counterfactuals for a DayPlan."""
    selected_ids = {item.ranked.case.external_id for item in plan.selected}
    avg_density = round(plan.impact / plan.minutes, 2) if plan.minutes else 0.0
    slack_capacity = max(0, capacity - plan.minutes)

    selected_notes = {}
    for item in plan.selected:
        case = item.ranked.case
        margin_min = round((case.due_at - item.completed_at).total_seconds() / 60, 1)
        density = round(case.impact / case.effort, 2)
        if plan.key == "protect-deadlines":
            reason = f"Earliest-deadline optimal subset (+{margin_min:g} min SLA margin)"
        elif plan.key == "maximum-impact":
            sla_note = f"+{margin_min:g} min before SLA" if margin_min >= 0 else f"{abs(margin_min):g} min past SLA"
            reason = f"Optimal impact packing ({density:.2f} pts/min; {sla_note})"
        elif item.ranked.contributions:
            top_factor = max(item.ranked.contributions.items(), key=lambda kv: kv[1])[0]
            reason = f"Top factor: {top_factor} (score {item.ranked.score:.3f})"
        else:
            reason = f"FIFO arrival order ({density:.2f} pts/min)"
        selected_notes[case.external_id] = {
            "margin_minutes": margin_min,
            "density": density,
            "reason": reason,
        }

    excluded_cases = [case for case in cases if case.external_id not in selected_ids]
    excluded_cases.sort(key=lambda c: (-c.impact, c.due_at, c.external_id))
    excluded_notes = []
    for case in excluded_cases[:max_excluded]:
        density = round(case.impact / case.effort, 2)
        sla_state, slack_min = case_sla_status(case, as_of)
        if case.effort > capacity:
            extra = case.effort - capacity
            code = "exceeds_capacity"
            reason = f"Effort ({case.effort} min) exceeds daily budget ({capacity} min)."
            counterfactual = f"Increase daily capacity by at least +{extra} min."
        elif plan.key == "protect-deadlines" and slack_min < 0:
            short = math.ceil(abs(slack_min))
            code = "deadline_impossible"
            reason = f"Cannot finish before deadline even if started immediately (short by {short} min)."
            counterfactual = f"Extend deadline by +{short} min or reduce effort by -{short} min."
        elif plan.key == "maximum-impact" and case.impact == 0:
            code = "zero_impact"
            reason = "Zero impact points; solver minimizes minutes used on ties."
            counterfactual = "Assign positive business impact if this case must be prioritized."
        else:
            code = "displaced_by_objective"
            extra_needed = max(1, case.effort - slack_capacity)
            if plan.key == "protect-deadlines":
                reason = (
                    f"Displaced by cases that fit more on-time completions within {capacity} min "
                    f"({density:.2f} pts/min vs plan avg {avg_density:.2f})."
                )
            else:
                reason = (
                    f"Displaced by higher-density packing "
                    f"({density:.2f} pts/min vs plan avg {avg_density:.2f} pts/min)."
                )
            counterfactual = (
                f"Add +{extra_needed} min capacity (or free {extra_needed} min) to include without displacing current plan."
            )
        excluded_notes.append({
            "external_id": case.external_id,
            "category": case.category,
            "impact": case.impact,
            "effort": case.effort,
            "density": density,
            "sla_state": sla_state,
            "code": code,
            "reason": reason,
            "counterfactual": counterfactual,
        })

    return {
        "selected_notes": selected_notes,
        "excluded_notes": excluded_notes,
        "excluded_total": len(excluded_cases),
        "avg_density": avg_density,
        "slack_capacity": slack_capacity,
    }


def capacity_sensitivity(cases, as_of, base_capacity, objective):
    """Evaluate objective outcomes across -20%..+20% daily capacity perturbations in one DP pass."""
    from .day_planning import day_plans_for_capacities

    deltas = (-20, -10, 0, 10, 20)
    cap_delta = {}
    for delta in deltas:
        cap = max(0, min(1440, round(base_capacity * (1 + delta / 100))))
        if cap not in cap_delta:
            cap_delta[cap] = delta

    plans_by_cap = day_plans_for_capacities(cases, as_of, list(cap_delta.keys()), objective)
    points = []
    for cap, delta in cap_delta.items():
        plan = plans_by_cap[cap]
        utilization = round(100 * plan.minutes / cap, 1) if cap else 0.0
        points.append({
            "delta_pct": delta,
            "capacity": cap,
            "impact": plan.impact,
            "cases": len(plan.selected),
            "on_time": plan.on_time,
            "minutes": plan.minutes,
            "utilization_pct": utilization,
            "is_base": cap == base_capacity,
        })
    points.sort(key=lambda row: row["capacity"])
    prev = None
    for row in points:
        if prev is not None and row["capacity"] > prev["capacity"]:
            row["marginal_impact_per_min"] = round(
                (row["impact"] - prev["impact"]) / (row["capacity"] - prev["capacity"]), 2
            )
        else:
            row["marginal_impact_per_min"] = None
        prev = row
    return points


def historical_effort_calibration():
    """Estimate actual/planned effort multipliers per category from completed work items."""
    rows = list(
        WorkItem.objects.filter(
            status=WorkItem.Status.COMPLETED,
            actual_minutes__isnull=False,
            planned_minutes__gt=0,
        ).values_list("case__category", "planned_minutes", "actual_minutes")
    )
    by_category = {}
    all_ratios = []
    for category, planned, actual in rows:
        ratio = actual / planned
        by_category.setdefault(category, []).append(ratio)
        all_ratios.append(ratio)

    categories = {}
    for category, ratios in sorted(by_category.items()):
        mu = mean(ratios)
        cv = (stdev(ratios) / mu) if len(ratios) >= MIN_CATEGORY_SAMPLES and mu > 0 else DEFAULT_CV
        categories[category] = {
            "samples": len(ratios),
            "mean_ratio": round(mu, 3),
            "cv": round(min(1.0, max(0.05, cv)), 3),
        }

    global_mean = round(mean(all_ratios), 3) if all_ratios else DEFAULT_MEAN_RATIO
    global_cv = (
        round(min(1.0, max(0.05, stdev(all_ratios) / global_mean)), 3)
        if len(all_ratios) >= MIN_CATEGORY_SAMPLES and global_mean > 0
        else DEFAULT_CV
    )
    return {
        "total_samples": len(all_ratios),
        "global_mean_ratio": global_mean,
        "global_cv": global_cv,
        "categories": categories,
    }


def _sample_lognormal_minutes(rng, planned_minutes, mean_ratio, cv):
    """Sample positive realized minutes from a lognormal matching (mean_ratio, cv)."""
    target_mean = max(1.0, planned_minutes * mean_ratio)
    sigma2 = math.log(1.0 + cv * cv)
    sigma = math.sqrt(sigma2)
    mu = math.log(target_mean) - 0.5 * sigma2
    return max(1.0, rng.lognormvariate(mu, sigma))


def simulate_plan_risk(plan, as_of, capacity, *, calibration=None, trials=200, seed=42):
    """Run deterministic Monte Carlo stress test on a DayPlan under effort uncertainty."""
    cal = calibration or {
        "total_samples": 0,
        "global_mean_ratio": DEFAULT_MEAN_RATIO,
        "global_cv": DEFAULT_CV,
        "categories": {},
    }
    if not plan.selected or trials <= 0:
        return {
            "trials": trials,
            "seed": seed,
            "calibrated_from_history": cal["total_samples"] > 0,
            "history_samples": cal["total_samples"],
            "plan_completion_prob_pct": 100.0 if not plan.selected else 0.0,
            "p50_minutes": 0.0,
            "p90_minutes": 0.0,
            "p95_minutes": 0.0,
            "expected_on_time": 0.0,
            "p10_on_time": 0,
            "risk_level": "low",
            "category_notes": [],
        }

    rng = Random(seed)
    totals = []
    on_time_counts = []
    within_capacity = 0
    used_categories = set()

    # Precompute lognormal parameters and deadline offsets in minutes outside the trial loop.
    precomputed = []
    for item in plan.selected:
        case = item.ranked.case
        used_categories.add(case.category)
        cat_stats = cal["categories"].get(case.category)
        if cat_stats and cat_stats["samples"] >= MIN_CATEGORY_SAMPLES:
            ratio, cv = cat_stats["mean_ratio"], cat_stats["cv"]
        else:
            ratio, cv = cal["global_mean_ratio"], cal["global_cv"]
        target_mean = max(1.0, case.effort * ratio)
        sigma2 = math.log(1.0 + cv * cv)
        sigma = math.sqrt(sigma2)
        mu = math.log(target_mean) - 0.5 * sigma2
        due_offset_min = (case.due_at - as_of).total_seconds() / 60.0
        precomputed.append((mu, sigma, due_offset_min))

    lognorm = rng.lognormvariate
    for _ in range(trials):
        elapsed = 0.0
        on_time = 0
        for mu, sigma, due_offset_min in precomputed:
            sample = lognorm(mu, sigma)
            elapsed += sample if sample > 1.0 else 1.0
            if elapsed <= due_offset_min:
                on_time += 1
        totals.append(elapsed)
        on_time_counts.append(on_time)
        if elapsed <= capacity:
            within_capacity += 1

    totals.sort()
    on_time_counts.sort()
    prob = round(100.0 * within_capacity / trials, 1)
    risk_level = "low" if prob >= 80.0 else ("moderate" if prob >= 50.0 else "high")
    category_notes = [
        {"category": cat, **cal["categories"][cat]}
        for cat in sorted(used_categories)
        if cat in cal["categories"]
    ]

    return {
        "trials": trials,
        "seed": seed,
        "calibrated_from_history": cal["total_samples"] > 0,
        "history_samples": cal["total_samples"],
        "plan_completion_prob_pct": prob,
        "p50_minutes": round(_nearest_rank(totals, 0.50), 1),
        "p90_minutes": round(_nearest_rank(totals, 0.90), 1),
        "p95_minutes": round(_nearest_rank(totals, 0.95), 1),
        "expected_on_time": round(mean(on_time_counts), 1),
        "p10_on_time": _nearest_rank(on_time_counts, 0.10),
        "risk_level": risk_level,
        "category_notes": category_notes,
    }
