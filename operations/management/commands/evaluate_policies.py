import csv
from time import perf_counter

from django.core.management.base import BaseCommand

from operations.decision import POLICIES, allocate, rank
from operations.ingestion import SCENARIOS, synthetic_cases
from operations.management.commands.generate_cases import REFERENCE_TIME

SEEDS = (7, 42, 103)
DAILY_CAPACITY = 480
DAYS = 10


class Command(BaseCommand):
    help = "Compare both policies across three scenarios and three fixed seeds."

    def handle(self, *args, **options):
        writer = None
        for scenario in SCENARIOS:
            for seed in SEEDS:
                cases = list(synthetic_cases(seed=seed, count=1000, as_of=REFERENCE_TIME, scenario=scenario))
                for policy in POLICIES:
                    started = perf_counter()
                    result = allocate(rank(cases, policy, REFERENCE_TIME), REFERENCE_TIME,
                                      daily_capacity=DAILY_CAPACITY, days=DAYS)
                    row = {"scenario": scenario, "seed": seed, "policy": policy.name, **result.metrics,
                           "engine_ms": round((perf_counter() - started) * 1000, 3)}
                    if writer is None:
                        writer = csv.DictWriter(self.stdout, fieldnames=list(row), lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(row)
