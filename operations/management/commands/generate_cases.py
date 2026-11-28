from datetime import datetime, timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from operations.ingestion import SCENARIOS, synthetic_csv

REFERENCE_TIME = datetime(2026, 1, 15, 9, tzinfo=timezone.utc)


class Command(BaseCommand):
    help = "Write a deterministic synthetic case CSV."

    def add_arguments(self, parser):
        parser.add_argument("output", type=Path)
        parser.add_argument("--seed", type=int, default=7)
        parser.add_argument("--count", type=int, default=1000)
        parser.add_argument("--scenario", choices=SCENARIOS, default="normal")

    def handle(self, *args, output, seed, count, scenario, **options):
        try:
            content = synthetic_csv(seed=seed, count=count, as_of=REFERENCE_TIME, scenario=scenario)
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("xb") as file:
                file.write(content)
        except (OSError, ValueError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"Wrote {count} synthetic cases to {output}.")
