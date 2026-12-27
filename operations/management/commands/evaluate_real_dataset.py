"""Evaluate DecisionOps against the public UCI Incident Management dataset (CC BY 4.0)."""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
from statistics import median
from time import perf_counter
import urllib.request
import zipfile

from django.core.management.base import BaseCommand, CommandError

from operations.analytics import explain_day_plan, simulate_plan_risk
from operations.day_planning import day_plans
from operations.decision import POLICIES, CaseInput, allocate, rank

UCI_DATASET_URL = (
    "https://archive.ics.uci.edu/static/public/498/"
    "incident+management+process+enriched+event+log.zip"
)
DEFAULT_CACHE = Path("data/datasets/uci_incident_event_log.zip")

IMPACT_SCORE = {
    "1 - High": 90,
    "2 - Medium": 60,
    "3 - Low": 30,
}
PRIORITY_BONUS = {
    "1 - Critical": 10,
    "2 - High": 5,
    "3 - Moderate": 0,
    "4 - Low": -5,
}
PRIORITY_SLA_HOURS = {
    "1 - Critical": 4,
    "2 - High": 8,
    "3 - Moderate": 24,
    "4 - Low": 72,
}


def _parse_uci_dt(raw):
    text = (raw or "").strip()
    if not text or text == "?":
        return None
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _ensure_dataset(cache_path, *, skip_download=False):
    if cache_path.exists():
        return cache_path
    if skip_download:
        raise CommandError(f"Dataset not found at {cache_path} and --no-download was specified.")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(UCI_DATASET_URL, headers={"User-Agent": "DecisionOps-Evaluator/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    cache_path.write_bytes(data)
    return cache_path


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_uci_incidents(zip_path, *, max_incidents=1000):
    """Parse consolidated unique ServiceNow incidents from the UCI event log ZIP."""
    incidents = {}
    raw_rows = 0
    malformed = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            raise CommandError("No CSV file found inside the UCI dataset archive.")
        with zf.open(csv_names[0], "r") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace"))
            for row in reader:
                raw_rows += 1
                number = (row.get("number") or "").strip()
                if not number:
                    malformed += 1
                    continue
                opened = _parse_uci_dt(row.get("opened_at"))
                if opened is None:
                    malformed += 1
                    continue
                resolved = _parse_uci_dt(row.get("resolved_at")) or _parse_uci_dt(row.get("closed_at"))
                due = _parse_uci_dt(row.get("sla_due"))
                category = ((row.get("category") or "general").strip() or "general")[:60]
                if category == "?":
                    category = "uncategorized"
                impact_label = (row.get("impact") or "").strip()
                priority_label = (row.get("priority") or "").strip()

                existing = incidents.get(number)
                if existing is None:
                    incidents[number] = {
                        "external_id": number[:80],
                        "category": category,
                        "created_at": opened,
                        "resolved_at": resolved,
                        "due_at": due,
                        "impact_label": impact_label,
                        "priority_label": priority_label,
                    }
                else:
                    if resolved and (existing["resolved_at"] is None or resolved > existing["resolved_at"]):
                        existing["resolved_at"] = resolved
                    if due and existing["due_at"] is None:
                        existing["due_at"] = due

    # Convert to DecisionOps CaseInput objects, sorted by creation time.
    ordered = sorted(incidents.values(), key=lambda item: (item["created_at"], item["external_id"]))
    efforts_observed = []
    cases = []
    sla_native_count = 0
    sla_imputed_count = 0
    for inc in ordered[:max_incidents]:
        created = inc["created_at"]
        resolved = inc["resolved_at"]
        if resolved and resolved > created:
            raw_min = int((resolved - created).total_seconds() // 60)
            # Active operator touch-time bounded to a realistic shift range [5, 240] min.
            effort = max(5, min(240, max(5, raw_min // 10 if raw_min > 240 else raw_min)))
        else:
            effort = 30
        efforts_observed.append(effort)

        due = inc["due_at"]
        if due is None or due < created:
            sla_imputed_count += 1
            sla_hours = PRIORITY_SLA_HOURS.get(inc["priority_label"], 24)
            due = created + timedelta(hours=sla_hours)
        else:
            sla_native_count += 1

        base_impact = IMPACT_SCORE.get(inc["impact_label"], 50)
        bonus = PRIORITY_BONUS.get(inc["priority_label"], 0)
        impact = max(1, min(100, base_impact + bonus))

        cases.append(CaseInput(
            external_id=inc["external_id"],
            category=inc["category"],
            created_at=created,
            due_at=due,
            impact=impact,
            effort=effort,
        ))

    evaluated = len(cases)
    stats = {
        "raw_event_rows": raw_rows,
        "unique_incidents_total": len(incidents),
        "malformed_rows": malformed,
        "evaluated_cases": evaluated,
        "categories_count": len({c.category for c in cases}),
        "median_effort_min": round(median(efforts_observed), 1) if efforts_observed else 0,
        "max_effort_min": max(efforts_observed) if efforts_observed else 0,
        "sla_native_count": sla_native_count,
        "sla_imputed_count": sla_imputed_count,
        "sla_imputed_pct": round(100.0 * sla_imputed_count / evaluated, 1) if evaluated else 0.0,
    }
    return cases, stats


class Command(BaseCommand):
    help = "Download (if needed) and evaluate DecisionOps on the public UCI Incident Management dataset (CC BY 4.0)."

    def add_arguments(self, parser):
        parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
        parser.add_argument("--no-download", action="store_true")
        parser.add_argument("--limit", type=int, default=1000)
        parser.add_argument("--capacity", type=int, default=480)
        parser.add_argument("--days", type=int, default=10)
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, cache, no_download, limit, capacity, days, as_json, **options):
        zip_path = _ensure_dataset(cache, skip_download=no_download)
        checksum = _sha256(zip_path)
        cases, stats = load_uci_incidents(zip_path, max_incidents=limit)
        if not cases:
            raise CommandError("No valid cases parsed from dataset.")

        # Reference time: 75th percentile of creation timestamps so backlog contains realistic mix of ages & SLAs.
        as_of = sorted(c.created_at for c in cases)[int(len(cases) * 0.75)]
        open_at_ref = [c for c in cases if c.created_at <= as_of]

        policy_results = []
        for policy in POLICIES:
            started = perf_counter()
            res = allocate(rank(open_at_ref, policy, as_of), as_of, daily_capacity=capacity, days=days)
            elapsed_ms = round((perf_counter() - started) * 1000, 3)
            policy_results.append({
                "policy": policy.name,
                "version": policy.version,
                "engine_ms": elapsed_ms,
                **res.metrics,
            })

        day_started = perf_counter()
        plans = day_plans(open_at_ref[:1000], as_of, capacity)
        day_ms = round((perf_counter() - day_started) * 1000, 3)

        day_summary = []
        for plan in plans:
            risk = simulate_plan_risk(plan, as_of, capacity, trials=200, seed=42)
            exp = explain_day_plan(open_at_ref[:1000], plan, as_of, capacity, max_excluded=3)
            day_summary.append({
                "strategy": plan.key,
                "cases": len(plan.selected),
                "impact": plan.impact,
                "minutes": plan.minutes,
                "on_time": plan.on_time,
                "mc_fits_prob_pct": risk["plan_completion_prob_pct"],
                "mc_p90_minutes": risk["p90_minutes"],
                "excluded_total": exp["excluded_total"],
            })

        payload = {
            "dataset": {
                "name": "UCI Incident Management Process Enriched Event Log (ID 498)",
                "license": "CC BY 4.0",
                "url": UCI_DATASET_URL,
                "sha256": checksum,
                "size_bytes": zip_path.stat().st_size,
            },
            "stats": stats,
            "as_of": as_of.isoformat(),
            "open_at_ref": len(open_at_ref),
            "daily_capacity": capacity,
            "days": days,
            "policy_comparison": policy_results,
            "day_planning_ms": day_ms,
            "day_planning": day_summary,
        }

        if as_json:
            self.stdout.write(json.dumps(payload, indent=2))
            return

        self.stdout.write(f"Dataset: {payload['dataset']['name']} ({payload['dataset']['license']})")
        self.stdout.write(f"SHA-256: {checksum} | Size: {payload['dataset']['size_bytes']:,} bytes")
        self.stdout.write(
            f"Parsed {stats['raw_event_rows']:,} events -> {stats['unique_incidents_total']:,} unique incidents "
            f"(evaluated {len(open_at_ref)} open at {as_of.isoformat()}, {stats['categories_count']} categories, "
            f"median effort {stats['median_effort_min']} min)"
        )
        self.stdout.write("\nMulti-day policy comparison:")
        for row in policy_results:
            self.stdout.write(
                f"  {row['policy']:10s} | processed={row['processed']:3d} | on_time={row['on_time']:3d} "
                f"({row['sla_met_pct']:5.1f}%) | impact={row['processed_impact']:5d} | "
                f"util={row['utilization_pct']:5.1f}% | {row['engine_ms']:.2f} ms"
            )
        self.stdout.write(f"\nFirst-day optimization ({day_ms:.2f} ms total):")
        for row in day_summary:
            self.stdout.write(
                f"  {row['strategy']:18s} | cases={row['cases']:2d} | impact={row['impact']:4d} | "
                f"on_time={row['on_time']:2d} | min={row['minutes']:3d}/{capacity} | "
                f"MC fits={row['mc_fits_prob_pct']:5.1f}% (P90={row['mc_p90_minutes']}m)"
            )
