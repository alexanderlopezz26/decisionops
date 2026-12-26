"""Idempotent cloud/web bootstrap command to prevent open /setup/ hijacking."""
from __future__ import annotations

import os

from django.core.management.base import BaseCommand

from operations.accounts import bootstrap_initial_admin, has_any_users
from operations.ingestion import import_csv

SAMPLE_CSV = (
    "external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
    "INC-2026-001,payments,2026-11-01T08:00:00Z,2026-11-01T12:00:00Z,95,45,open\n"
    "INC-2026-002,logistics,2026-11-01T08:15:00Z,2026-11-01T14:00:00Z,80,60,open\n"
    "INC-2026-003,billing,2026-11-01T08:30:00Z,2026-11-01T10:30:00Z,70,30,open\n"
    "INC-2026-004,warehouse,2026-11-01T09:00:00Z,2026-11-02T09:00:00Z,55,90,open\n"
    "INC-2026-005,security,2026-11-01T09:10:00Z,2026-11-01T11:00:00Z,100,40,open\n"
)


class Command(BaseCommand):
    help = "Idempotently bootstrap initial admin from env vars and optionally seed sample cases."

    def add_arguments(self, parser):
        parser.add_argument("--seed-sample", action="store_true", help="Import a small realistic sample CSV batch.")

    def handle(self, *args, **options):
        username = (os.environ.get("DECISIONOPS_ADMIN_USER") or "").strip()
        password = os.environ.get("DECISIONOPS_ADMIN_PASSWORD") or ""
        if not has_any_users() and username and password:
            bootstrap_initial_admin(username=username, password=password)
            self.stdout.write(self.style.SUCCESS(f"Bootstrapped initial admin user '{username}'."))
        elif has_any_users():
            self.stdout.write("Workspace users already exist; skipping admin bootstrap.")
        else:
            self.stdout.write("DECISIONOPS_ADMIN_USER/PASSWORD not set; skipping admin bootstrap.")

        if options.get("seed_sample"):
            batch = import_csv(SAMPLE_CSV.encode("utf-8"), "web-sample-backlog.csv")
            self.stdout.write(f"Sample batch ready ({batch.valid_count} valid cases).")
