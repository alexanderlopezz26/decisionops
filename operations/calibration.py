"""Chronological uncertainty calibration, backtesting, and dataset assumption audits.

Separates strictly between:
- `real_operations`: completed WorkItem records from live workspace execution.
- `dataset_benchmark`: historical UCI ServiceNow incidents (offline research benchmark).

Monte Carlo and quantile outputs are empirical stress-test intervals conditioned on
historical variance, never guaranteed predictions.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import io
import math
from pathlib import Path
from statistics import mean, stdev
import zipfile

from .models import WorkItem

Z_SCORES = {0.50: 0.0, 0.90: 1.2815515655446004, 0.95: 1.6448536269514722}
MIN_GROUP_HISTORY = 5
MIN_WARMUP_SAMPLES = 5
DISCLAIMER = (
    "P50/P90/P95 intervals are empirical stress-test estimates calibrated from past residuals; "
    "they are not guaranteed predictions and require ongoing recalibration as operations evolve."
)


@dataclass(frozen=True)
class CalibrationObservation:
    external_id: str
    group: str
    planned_minutes: float
    actual_minutes: float
    completed_at: datetime
    sla_minutes: float | None = None
    on_time: bool | None = None


def wilson_ci_95(successes: int, total: int) -> tuple[float, float]:
    """95% Wilson score confidence interval (percentage 0..100)."""
    if total <= 0:
        return 0.0, 100.0
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return round(max(0.0, (center - half) * 100.0), 1), round(min(100.0, (center + half) * 100.0), 1)


def _pinball_loss(actual: float, predicted: float, q: float) -> float:
    err = actual - predicted
    return max(q * err, (q - 1.0) * err)


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _fit_ratios(ratios: list[float]) -> tuple[float, float]:
    if not ratios:
        return 1.0, 0.20
    mu = max(0.1, mean(ratios))
    cv = (stdev(ratios) / mu) if len(ratios) >= 2 and mu > 0 else 0.20
    return mu, min(1.5, max(0.05, cv))


def _predict_lognormal(planned: float, mu_ratio: float, cv: float) -> dict:
    target_mean = max(1.0, planned * mu_ratio)
    sigma2 = math.log(1.0 + cv * cv)
    sigma = math.sqrt(sigma2)
    mu = math.log(target_mean) - 0.5 * sigma2
    return {
        "p50": max(1.0, math.exp(mu + sigma * Z_SCORES[0.50])),
        "p90": max(1.0, math.exp(mu + sigma * Z_SCORES[0.90])),
        "p95": max(1.0, math.exp(mu + sigma * Z_SCORES[0.95])),
        "mean": target_mean,
        "cdf": lambda x: _normal_cdf((math.log(max(1e-6, x)) - mu) / max(1e-6, sigma)),
    }


def _predict_gamma(planned: float, mu_ratio: float, cv: float) -> dict:
    """Gamma quantiles via Wilson-Hilferty cube-root approximation (pure Python)."""
    target_mean = max(1.0, planned * mu_ratio)
    k = max(0.25, 1.0 / (cv * cv))
    theta = target_mean / k

    def gamma_q(z: float) -> float:
        term = 1.0 - 1.0 / (9.0 * k) + z * math.sqrt(1.0 / (9.0 * k))
        val = k * theta * (max(0.05, term) ** 3)
        return max(1.0, val)

    def gamma_cdf(x: float) -> float:
        if x <= 0:
            return 0.0
        cube = (x / (k * theta)) ** (1.0 / 3.0)
        z = (cube - (1.0 - 1.0 / (9.0 * k))) / math.sqrt(1.0 / (9.0 * k))
        return _normal_cdf(z)

    return {
        "p50": gamma_q(Z_SCORES[0.50]),
        "p90": gamma_q(Z_SCORES[0.90]),
        "p95": gamma_q(Z_SCORES[0.95]),
        "mean": target_mean,
        "cdf": gamma_cdf,
    }


def _predict_empirical(planned: float, ratios: list[float]) -> dict:
    if not ratios:
        return {"p50": planned, "p90": planned * 1.25, "p95": planned * 1.35, "mean": planned, "cdf": lambda x: 1.0 if x >= planned else 0.0}
    ordered = sorted(ratios)

    def q_val(q: float) -> float:
        idx = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * q) - 1))
        return max(1.0, planned * ordered[idx])

    return {
        "p50": q_val(0.50),
        "p90": q_val(0.90),
        "p95": q_val(0.95),
        "mean": max(1.0, planned * mean(ordered)),
        "cdf": lambda x: sum(1 for r in ordered if planned * r <= x) / len(ordered),
    }


def _predict_simple_planned(planned: float) -> dict:
    p = max(1.0, planned)
    return {"p50": p, "p90": p, "p95": p, "mean": p, "cdf": lambda x: 1.0 if x >= p else 0.0}


def _predict_moving_average(planned: float, ratios: list[float], window: int = 10) -> dict:
    recent = ratios[-window:] if ratios else [1.0]
    est = max(1.0, planned * mean(recent))
    return {"p50": est, "p90": est * 1.15, "p95": est * 1.25, "mean": est, "cdf": lambda x: 1.0 if x >= est else 0.0}


def chronological_backtest(
    observations: list[CalibrationObservation],
    *,
    data_source: str = "real_operations",
    min_warmup: int = MIN_WARMUP_SAMPLES,
) -> dict:
    """Walk-forward chronological backtest comparing calibrated distributions vs simple baselines."""
    ordered = sorted(
        [o for o in observations if o.planned_minutes > 0 and o.actual_minutes > 0],
        key=lambda o: (o.completed_at, o.external_id),
    )
    total = len(ordered)
    if total < max(3, min_warmup + 1):
        return {
            "data_source": data_source,
            "disclaimer": DISCLAIMER,
            "sufficient_data": False,
            "total_observations": total,
            "evaluated_observations": 0,
            "warmup_observations": total,
            "models": [],
            "groups": [],
            "error_trend": [],
            "recommended_model": None,
        }

    warmup = min(max(3, min_warmup), max(3, total // 4))
    global_ratios = [o.actual_minutes / o.planned_minutes for o in ordered[:warmup]]
    group_ratios: dict[str, list[float]] = {}
    for o in ordered[:warmup]:
        group_ratios.setdefault(o.group, []).append(o.actual_minutes / o.planned_minutes)

    model_names = ("lognormal", "gamma", "empirical", "simple_moving_avg", "simple_planned")
    accum = {
        m: {
            "abs_err": [],
            "sq_err": [],
            "ape": [],
            "pinball_50": [],
            "pinball_90": [],
            "pinball_95": [],
            "cov_50": 0,
            "cov_90": 0,
            "cov_95": 0,
            "brier": [],
        }
        for m in model_names
    }
    group_accum: dict[str, dict] = {}
    error_series = []

    for idx, obs in enumerate(ordered[warmup:], start=warmup):
        grp_hist = group_ratios.get(obs.group, [])
        active_ratios = grp_hist if len(grp_hist) >= MIN_GROUP_HISTORY else global_ratios
        mu_r, cv = _fit_ratios(active_ratios)

        preds = {
            "lognormal": _predict_lognormal(obs.planned_minutes, mu_r, cv),
            "gamma": _predict_gamma(obs.planned_minutes, mu_r, cv),
            "empirical": _predict_empirical(obs.planned_minutes, active_ratios),
            "simple_moving_avg": _predict_moving_average(obs.planned_minutes, active_ratios),
            "simple_planned": _predict_simple_planned(obs.planned_minutes),
        }

        actual = obs.actual_minutes
        for name, pr in preds.items():
            st = accum[name]
            err = actual - pr["p50"]
            st["abs_err"].append(abs(err))
            st["sq_err"].append(err * err)
            st["ape"].append(abs(err) / actual * 100.0)
            st["pinball_50"].append(_pinball_loss(actual, pr["p50"], 0.50))
            st["pinball_90"].append(_pinball_loss(actual, pr["p90"], 0.90))
            st["pinball_95"].append(_pinball_loss(actual, pr["p95"], 0.95))
            if actual <= pr["p50"]:
                st["cov_50"] += 1
            if actual <= pr["p90"]:
                st["cov_90"] += 1
            if actual <= pr["p95"]:
                st["cov_95"] += 1
            if obs.sla_minutes is not None and obs.on_time is not None:
                prob_ot = min(1.0, max(0.0, pr["cdf"](obs.sla_minutes)))
                outcome = 1.0 if obs.on_time else 0.0
                st["brier"].append((prob_ot - outcome) ** 2)

        # Track per-group calibration under LogNormal (primary parametric model).
        ln = preds["lognormal"]
        ga = group_accum.setdefault(
            obs.group,
            {"n": 0, "ratios": [], "abs_err": [], "cov_90": 0, "cov_95": 0, "pinball_90": []},
        )
        ga["n"] += 1
        ga["ratios"].append(actual / obs.planned_minutes)
        ga["abs_err"].append(abs(actual - ln["p50"]))
        ga["pinball_90"].append(_pinball_loss(actual, ln["p90"], 0.90))
        if actual <= ln["p90"]:
            ga["cov_90"] += 1
        if actual <= ln["p95"]:
            ga["cov_95"] += 1

        error_series.append({
            "step": idx - warmup + 1,
            "external_id": obs.external_id,
            "completed_at": obs.completed_at.isoformat(),
            "planned": round(obs.planned_minutes, 1),
            "actual": round(actual, 1),
            "lognormal_p50": round(ln["p50"], 1),
            "lognormal_p90": round(ln["p90"], 1),
            "abs_error": round(abs(actual - ln["p50"]), 1),
            "covered_p90": actual <= ln["p90"],
        })

        # Strictly update history AFTER scoring observation `obs` (walk-forward).
        ratio = actual / obs.planned_minutes
        global_ratios.append(ratio)
        group_ratios.setdefault(obs.group, []).append(ratio)

    eval_n = total - warmup
    model_rows = []
    for name in model_names:
        st = accum[name]
        cov50 = round(100.0 * st["cov_50"] / eval_n, 1)
        cov90 = round(100.0 * st["cov_90"] / eval_n, 1)
        cov95 = round(100.0 * st["cov_95"] / eval_n, 1)
        ci90_lo, ci90_hi = wilson_ci_95(st["cov_90"], eval_n)
        ci95_lo, ci95_hi = wilson_ci_95(st["cov_95"], eval_n)
        model_rows.append({
            "model": name,
            "mae_minutes": round(mean(st["abs_err"]), 2),
            "rmse_minutes": round(math.sqrt(mean(st["sq_err"])), 2),
            "mape_pct": round(mean(st["ape"]), 1),
            "pinball_p50": round(mean(st["pinball_50"]), 2),
            "pinball_p90": round(mean(st["pinball_90"]), 2),
            "pinball_p95": round(mean(st["pinball_95"]), 2),
            "coverage_p50_pct": cov50,
            "coverage_p90_pct": cov90,
            "coverage_p90_ci95": [ci90_lo, ci90_hi],
            "coverage_p95_pct": cov95,
            "coverage_p95_ci95": [ci95_lo, ci95_hi],
            "calibration_gap_p90": round(abs(cov90 - 90.0), 1),
            "brier_score_sla": round(mean(st["brier"]), 4) if st["brier"] else None,
        })

    model_rows.sort(key=lambda r: (r["pinball_p90"], r["mae_minutes"]))
    recommended = model_rows[0]["model"] if model_rows else None

    group_rows = []
    for grp, ga in sorted(group_accum.items(), key=lambda kv: (-kv[1]["n"], kv[0])):
        n = ga["n"]
        ci90_lo, ci90_hi = wilson_ci_95(ga["cov_90"], n)
        group_rows.append({
            "group": grp,
            "samples": n,
            "mean_ratio": round(mean(ga["ratios"]), 3),
            "mae_minutes": round(mean(ga["abs_err"]), 2),
            "pinball_p90": round(mean(ga["pinball_90"]), 2),
            "coverage_p90_pct": round(100.0 * ga["cov_90"] / n, 1),
            "coverage_p90_ci95": [ci90_lo, ci90_hi],
            "coverage_p95_pct": round(100.0 * ga["cov_95"] / n, 1),
            "low_sample_warning": n < MIN_GROUP_HISTORY,
        })

    # Summarize error tracking into rolling buckets for UI display.
    bucket_size = max(1, eval_n // 5)
    trend = []
    for start in range(0, eval_n, bucket_size):
        chunk = error_series[start:start + bucket_size]
        if not chunk:
            continue
        trend.append({
            "window": f"#{chunk[0]['step']}–#{chunk[-1]['step']}",
            "samples": len(chunk),
            "mae_minutes": round(mean(c["abs_error"] for c in chunk), 2),
            "coverage_p90_pct": round(100.0 * sum(1 for c in chunk if c["covered_p90"]) / len(chunk), 1),
        })

    return {
        "data_source": data_source,
        "disclaimer": DISCLAIMER,
        "sufficient_data": True,
        "total_observations": total,
        "warmup_observations": warmup,
        "evaluated_observations": eval_n,
        "recommended_model": recommended,
        "models": model_rows,
        "groups": group_rows,
        "error_trend": trend,
        "recent_errors": error_series[-20:],
    }


def load_real_operational_observations() -> list[CalibrationObservation]:
    """Load completed operational WorkItems (strictly separated from research datasets)."""
    rows = (
        WorkItem.objects.filter(
            status=WorkItem.Status.COMPLETED,
            actual_minutes__isnull=False,
            completed_at__isnull=False,
            planned_minutes__gt=0,
        )
        .select_related("case", "plan")
        .order_by("completed_at", "pk")
    )
    observations = []
    for item in rows:
        sla_min = None
        on_time = None
        if item.planned_due_at and item.completed_at:
            start_ref = item.started_at or item.planned_start_at or (item.completed_at - timedelta(minutes=item.actual_minutes))
            sla_min = max(1.0, (item.planned_due_at - start_ref).total_seconds() / 60.0)
            on_time = item.completed_at <= item.planned_due_at
        observations.append(
            CalibrationObservation(
                external_id=item.case.external_id,
                group=item.case.category,
                planned_minutes=float(item.planned_minutes),
                actual_minutes=float(item.actual_minutes),
                completed_at=item.completed_at,
                sla_minutes=sla_min,
                on_time=on_time,
            )
        )
    return observations


def audit_uci_servicenow_dataset(zip_path: Path, *, max_incidents: int = 1000) -> dict:
    """Audit missing SLA rates, imputation hypotheses, and chronological backtest on UCI #498."""
    from operations.management.commands.evaluate_real_dataset import (
        PRIORITY_SLA_HOURS,
        _parse_uci_dt,
    )

    if not zip_path.is_file():
        return {"available": False, "path": str(zip_path), "data_source": "dataset_benchmark"}

    incidents = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        with zf.open(csv_names[0], "r") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace"))
            for row in reader:
                number = (row.get("number") or "").strip()
                opened = _parse_uci_dt(row.get("opened_at"))
                if not number or opened is None:
                    continue
                resolved = _parse_uci_dt(row.get("resolved_at")) or _parse_uci_dt(row.get("closed_at"))
                due = _parse_uci_dt(row.get("sla_due"))
                category = ((row.get("category") or "general").strip() or "general")[:60]
                if category == "?":
                    category = "uncategorized"
                priority = (row.get("priority") or "").strip()
                existing = incidents.get(number)
                if existing is None:
                    incidents[number] = {
                        "external_id": number,
                        "category": category,
                        "opened": opened,
                        "resolved": resolved,
                        "native_sla_due": due,
                        "priority": priority,
                    }
                else:
                    if resolved and (existing["resolved"] is None or resolved > existing["resolved"]):
                        existing["resolved"] = resolved
                    if due and existing["native_sla_due"] is None:
                        existing["native_sla_due"] = due

    ordered = sorted(incidents.values(), key=lambda x: (x["opened"], x["external_id"]))[:max_incidents]
    native_sla_valid = 0
    missing_or_invalid_sla = 0
    unresolved_fallback = 0
    priority_median_plan: dict[str, list[float]] = {}
    observations: list[CalibrationObservation] = []

    for inc in ordered:
        opened = inc["opened"]
        resolved = inc["resolved"]
        due = inc["native_sla_due"]
        if due is not None and due >= opened:
            native_sla_valid += 1
        else:
            missing_or_invalid_sla += 1
            due = opened + timedelta(hours=PRIORITY_SLA_HOURS.get(inc["priority"], 24))

        if resolved and resolved > opened:
            raw_min = int((resolved - opened).total_seconds() // 60)
            actual = float(max(5, min(240, raw_min // 10 if raw_min > 240 else raw_min)))
            # Simple prior estimate (priority-based baseline) to backtest residual uncertainty.
            prior_list = priority_median_plan.get(inc["priority"])
            planned = float(mean(prior_list[-20:])) if prior_list else 45.0
            priority_median_plan.setdefault(inc["priority"], []).append(actual)
            sla_min = max(5.0, (due - opened).total_seconds() / 60.0)
            observations.append(
                CalibrationObservation(
                    external_id=inc["external_id"],
                    group=inc["category"],
                    planned_minutes=planned,
                    actual_minutes=actual,
                    completed_at=resolved,
                    sla_minutes=sla_min,
                    on_time=resolved <= due,
                )
            )
        else:
            unresolved_fallback += 1

    total = len(ordered)
    backtest = chronological_backtest(observations, data_source="dataset_benchmark", min_warmup=30)
    return {
        "available": True,
        "data_source": "dataset_benchmark",
        "evaluated_incidents": total,
        "native_sla_present": native_sla_valid,
        "missing_or_invalid_sla": missing_or_invalid_sla,
        "missing_sla_pct": round(100.0 * missing_or_invalid_sla / total, 1) if total else 0.0,
        "unresolved_effort_fallback": unresolved_fallback,
        "sla_imputation_hypotheses": PRIORITY_SLA_HOURS,
        "effort_hypothesis": (
            "Active touch-time approximated from resolved_at - opened_at (scaled //10 when >240m, "
            "clamped to [5, 240] min; unresolved incidents default to 30 min)."
        ),
        "backtest": backtest,
    }
