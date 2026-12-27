"""Run chronological uncertainty calibration & backtesting (real operations vs UCI dataset)."""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import DatabaseError

from operations.calibration import (
    audit_uci_servicenow_dataset,
    chronological_backtest,
    load_real_operational_observations,
)
from operations.management.commands.evaluate_real_dataset import DEFAULT_CACHE


class Command(BaseCommand):
    help = "Run chronological backtesting and uncertainty calibration (separating real operations from UCI dataset)."

    def add_arguments(self, parser):
        parser.add_argument("--dataset", action="store_true", help="Include UCI ServiceNow dataset benchmark audit.")
        parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
        parser.add_argument("--limit", type=int, default=1000)
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, dataset, cache, limit, as_json, **options):
        try:
            real_obs = load_real_operational_observations()
        except DatabaseError:
            real_obs = []
        real_report = chronological_backtest(real_obs, data_source="real_operations")
        payload = {"real_operations": real_report}

        if dataset:
            payload["dataset_benchmark"] = audit_uci_servicenow_dataset(cache, max_incidents=limit)

        if as_json:
            self.stdout.write(json.dumps(payload, indent=2))
            return

        self.stdout.write("=== Real Operations Calibration (data_source=real_operations) ===")
        self.stdout.write(
            f"Observations: {real_report['total_observations']} "
            f"(evaluated={real_report['evaluated_observations']}, sufficient={real_report['sufficient_data']})"
        )
        for row in real_report["models"]:
            self.stdout.write(
                f"  {row['model']:18s} | MAE={row['mae_minutes']:6.2f}m | Pinball90={row['pinball_p90']:5.2f} | "
                f"Cov90={row['coverage_p90_pct']:5.1f}% CI95={row['coverage_p90_ci95']} | "
                f"Cov95={row['coverage_p95_pct']:5.1f}%"
            )

        if dataset and "dataset_benchmark" in payload:
            ds = payload["dataset_benchmark"]
            self.stdout.write("\n=== UCI ServiceNow Dataset Audit (data_source=dataset_benchmark — SEPARATE FROM LIVE OPS) ===")
            if not ds.get("available"):
                self.stdout.write(f"Dataset archive not cached at {ds['path']}.")
                return
            self.stdout.write(
                f"Evaluated: {ds['evaluated_incidents']} | Native SLA present: {ds['native_sla_present']} | "
                f"Missing/imputed SLA: {ds['missing_or_invalid_sla']} ({ds['missing_sla_pct']}%)"
            )
            bt = ds["backtest"]
            for row in bt["models"]:
                self.stdout.write(
                    f"  {row['model']:18s} | MAE={row['mae_minutes']:6.2f}m | Pinball90={row['pinball_p90']:5.2f} | "
                    f"Cov90={row['coverage_p90_pct']:5.1f}% CI95={row['coverage_p90_ci95']} | "
                    f"Brier={row['brier_score_sla']}"
                )
