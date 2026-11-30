import json
import platform
from collections import Counter
from datetime import datetime, timedelta, timezone
from math import ceil
from statistics import median
from time import perf_counter_ns

from django import get_version
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.test import Client
from django.urls import reverse

from operations.day_planning import OPTIMIZED
from operations.decision import CaseInput
from operations.ingestion import import_csv
from operations.multi_window import MAX_WINDOW_CASES, MAX_WINDOWS, multi_window_plan
from operations.simulation import compare_backlog
from operations.work_queue import publish_day, update_item

REFERENCE = datetime(2026, 1, 2, 9, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
GAP = 5


def _at(minutes):
    return REFERENCE + minutes * MINUTE


def scenarios():
    for count in (2, 4, 6, MAX_WINDOW_CASES):
        for window_count in range(1, MAX_WINDOWS + 1):
            for name, total in (("open-ties", 24), ("tight-capacity", 6)):
                width = total // window_count
                windows = [(_at(i * (width + GAP)), _at(i * (width + GAP) + width))
                           for i in range(window_count)]
                cases = [CaseInput(f"C{i}", "review", _at(-1), _at(60), 10,
                                   1 if name == "open-ties" else 1 + i % 4)
                         for i in range(count)]
                yield name, cases, windows
    windows = [(_at(i), _at(i + 8)) for i in (0, 13, 26)]
    cases = [CaseInput(f"C{i}", "review", _at(-1), _at(i % 4), 10 + i, 2) for i in range(8)]
    yield "deadline-wall", cases, windows
    windows = [(_at(i), _at(i + 2)) for i in (0, 7, 14)]
    cases = [CaseInput(f"C{i}", "review", _at(-1), _at(60), 10, 3) for i in range(8)]
    yield "indivisible-no-fit", cases, windows


def _search_counts(cases, windows, protect):
    """Count feasible prefixes by merging equal occupancy states outside the timed run."""
    ordered = sorted(cases, key=lambda c: (c.due_at, c.created_at, c.external_id) if protect
                     else (c.created_at, c.external_id))
    frontier = Counter({(0,) * len(windows): 1})
    visited, rejected = 1, 0
    for case in ordered:
        # Leaving the case pending preserves every current occupancy state.
        following = frontier.copy()
        for used, paths in frontier.items():
            for slot, (start, end) in enumerate(windows):
                minutes = used[slot] + case.effort
                latest = min(end, case.due_at) if protect else end
                if start + minutes * MINUTE > latest:
                    rejected += paths
                    continue
                following[used[:slot] + (minutes,) + used[slot + 1:]] += paths
        frontier = following
        visited += frontier.total()
    return {"visited_prefixes": visited, "rejected_placements": rejected, "feasible_leaves": frontier.total()}


def _measure(run, repetitions, check):
    for _ in range(2):
        check(run())
    timings = []
    for _ in range(repetitions):
        started = perf_counter_ns()
        result = run()
        elapsed = perf_counter_ns() - started
        check(result)
        timings.append(elapsed / 1_000_000)
    timings.sort()
    return {"p50_ms": round(median(timings), 3), "p95_ms": round(timings[ceil(0.95 * repetitions) - 1], 3),
            "max_ms": round(timings[-1], 3)}


def _solver_rows(repetitions):
    for name, cases, windows in scenarios():
        for strategy in OPTIMIZED:
            def run():
                return multi_window_plan(cases, REFERENCE, windows, strategy)

            expected = run()

            def check(plan):
                if plan != expected:
                    raise CommandError("Solver changed its result between identical runs.")

            yield {
                "scenario": name, "strategy": strategy, "cases": len(cases), "windows": len(windows),
                "capacity_minutes": sum((end - start) // MINUTE for start, end in windows),
                "reserved_gap_minutes": sum((right - left) // MINUTE
                                            for (_, left), (right, _) in zip(windows, windows[1:])),
                "selected": len(expected.selected), "on_time": expected.on_time, "impact": expected.impact,
                "used_minutes": expected.minutes,
                **_search_counts(cases, windows, strategy == "protect-deadlines"),
                **_measure(run, repetitions, check),
            }


def _web_rows(repetitions):
    call_command("migrate", verbosity=0)
    operator = get_user_model().objects.create_user(username="benchmark")
    csv_rows = ["external_id,category,created_at,due_at,impact,estimated_effort_minutes,status"]
    csv_rows.extend(f"C{i},review,{_at(-1).isoformat()},{_at(120).isoformat()},10,1,open"
                    for i in range(MAX_WINDOW_CASES))
    csv_rows.extend(f"R{i},review,{_at(i).isoformat()},{_at(120).isoformat()},{impact},1,open"
                    for i, impact in ((20, 90), (41, 100)))
    import_csv(("\n".join(csv_rows) + "\n").encode(), "benchmark.csv", operator)
    source = compare_backlog(as_of=REFERENCE, days=1, capacity=62, actor=operator)
    queue = publish_day(source.runs.get(policy__name="fifo"), 1, operator)
    for item in queue.items.all():
        update_item(item, operator, "defer", reason="Benchmark interruption")
    for offset in (20, 41):
        comparison = compare_backlog(as_of=_at(offset), days=1, capacity=1, actor=operator)
        reservation = publish_day(comparison.runs.get(policy__name="weighted"), 1, operator)
        if reservation.items.get().case.external_id != f"R{offset}":
            raise CommandError("Benchmark setup failed to reserve the expected gap.")

    client = Client(headers={"host": "localhost"})
    client.force_login(operator)
    url = reverse("replan-queue", args=[queue.pk])
    for strategy in OPTIMIZED:
        def run():
            return client.get(url, {"resume": REFERENCE.isoformat(), "strategy": strategy, "multi_window": "on"})

        def check(response):
            if response.status_code != 200 or b"Multiple gaps: 8 of 8 eligible cases proposed" not in response.content:
                raise CommandError(f"Authenticated preview returned HTTP {response.status_code} "
                                   "or an unexpected proposal.")

        yield {"scenario": "authenticated-open-ties", "strategy": strategy, "cases": MAX_WINDOW_CASES,
               "windows": 3, "capacity_minutes": 60, **_measure(run, repetitions, check)}


class Command(BaseCommand):
    help = "Benchmark exact multi-window replanning with fixed synthetic inputs."

    def add_arguments(self, parser):
        parser.add_argument("--repetitions", type=int, default=21)
        parser.add_argument("--include-web", action="store_true", help="Time authenticated requests with in-memory SQLite.")

    def handle(self, *args, **options):
        repetitions = options["repetitions"]
        if not 5 <= repetitions <= 101:
            raise CommandError("Use 5 to 101 repetitions.")
        include_web = options["include_web"]
        if include_web:
            database = connections["default"]
            if database.vendor != "sqlite" or database.settings_dict["NAME"] != ":memory:":
                raise CommandError("--include-web requires in-memory SQLite. Use --settings=config.test_sqlite.")
        report = {
            "environment": {"os": platform.system(), "architecture": platform.machine(),
                            "python": platform.python_version(), "django": get_version()},
            "repetitions": repetitions,
            "warmups": 2,
            "solver": list(_solver_rows(repetitions)),
            "web": list(_web_rows(repetitions)) if include_web else [],
        }
        self.stdout.write(json.dumps(report, indent=2))
