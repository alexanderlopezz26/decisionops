import csv
from time import perf_counter

from django.core.management.base import BaseCommand

from operations.day_planning import day_plans
from operations.ingestion import SCENARIOS, synthetic_cases
from operations.management.commands.generate_cases import REFERENCE_TIME


class Command(BaseCommand):
    help = "Benchmark four day plans on identical synthetic snapshots (seed 7)."

    def handle(self, *args, **options):
        writer = csv.writer(self.stdout, lineterminator="\n")
        writer.writerow(("scenario", "cases", "capacity", "strategy", "impact", "minutes", "on_time",
                         "completed", "comparison_ms"))
        for scenario in SCENARIOS:
            for count in (25, 250, 1000):
                cases = list(synthetic_cases(seed=7, count=count, as_of=REFERENCE_TIME, scenario=scenario))
                for capacity in (120, 480, 1440):
                    started = perf_counter()
                    plans = day_plans(cases, REFERENCE_TIME, capacity)
                    elapsed = round((perf_counter() - started) * 1000, 2)
                    for plan in plans:
                        writer.writerow((scenario, count, capacity, plan.strategy, plan.impact, plan.minutes,
                                         plan.on_time, len(plan.selected), elapsed))
