"""Reproducible benchmark comparing policies and solvers across scales."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import random

from django.core.management.base import BaseCommand

from operations.cpsat_adapter import cpsat_availability
from operations.resource_planner import (
    ResourceSpec,
    TaskSpec,
    compare_resource_solvers,
    plan_with_resources,
)

BASE_TIME = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
SKILLS_POOL = ("payments", "network", "security", "billing", "database", "tier2")


def _generate_benchmark_workload(*, seed: int, task_count: int, resource_count: int):
    rng = random.Random(seed)
    resources = []
    for i in range(resource_count):
        team = f"team-{(i % 3) + 1}"
        shift = ("day", "day", "swing")[i % 3]
        shift_start, shift_end = (0, 480) if shift == "day" else (120, 600)
        own_skills = tuple(sorted(rng.sample(SKILLS_POOL, k=min(4, len(SKILLS_POOL)))))
        resources.append(
            ResourceSpec(
                code=f"RES-{i + 1:02d}",
                name=f"Specialist {i + 1}",
                team_code=team,
                shift_name=shift,
                shift_start_minute=shift_start,
                shift_end_minute=shift_end,
                daily_capacity_minutes=480,
                max_load_pct=95,
                skills=own_skills,
                hourly_cost=round(40.0 + (i % 4) * 15.0, 2),
                unavailable_windows=((210, 240),) if i % 2 == 0 else (),
            )
        )

    tasks = []
    for j in range(1, task_count + 1):
        created = BASE_TIME - timedelta(hours=rng.randint(1, 72))
        due = BASE_TIME + timedelta(minutes=rng.randint(45, 720))
        req_skills = tuple(sorted(rng.sample(SKILLS_POOL, k=rng.choice((1, 1, 2)))))
        deps = (f"TASK-{j - 1:04d}",) if (j > 2 and j % 9 == 0) else ()
        tasks.append(
            TaskSpec(
                external_id=f"TASK-{j:04d}",
                category=rng.choice(("payments", "security", "billing", "network")),
                created_at=created,
                due_at=due,
                impact=rng.randint(20, 100),
                effort=rng.choice((20, 30, 45, 60, 75, 90, 120)),
                work_type=rng.choice(("incident", "change", "verification")),
                priority=rng.choice(("critical", "high", "medium", "low")),
                cost=round(rng.uniform(10.0, 80.0), 2),
                required_skills=req_skills,
                dependencies=deps,
            )
        )
    return tasks, resources


class Command(BaseCommand):
    help = "Benchmark FIFO, Weighted, SLA-Aware, Exact B&B, Heuristic+LS, and optional OR-Tools CP-SAT."

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, seed, as_json, **options):
        profiles = (
            ("small_12x3", 12, 3),
            ("medium_40x6", 40, 6),
            ("large_200x12", 200, 12),
        )
        solvers = ("fifo", "weighted", "sla_aware", "exact_bnb", "heuristic_ls")
        cp_info = cpsat_availability()
        if cp_info["available"]:
            solvers = (*solvers, "cpsat")

        report = {"seed": seed, "cpsat": cp_info, "workloads": []}
        for name, n_tasks, n_res in profiles:
            tasks, resources = _generate_benchmark_workload(seed=seed, task_count=n_tasks, resource_count=n_res)
            comp = compare_resource_solvers(tasks, resources, as_of=BASE_TIME, solvers=solvers)
            # Reproducibility verification on heuristic_ls & sla_aware (exact determinism).
            repeat = plan_with_resources(tasks, resources, as_of=BASE_TIME, solver="heuristic_ls")
            first_ids = [(a.task.external_id, a.resource_code, a.start_minute) for a in comp["plans"]["heuristic_ls"].assignments]
            repeat_ids = [(a.task.external_id, a.resource_code, a.start_minute) for a in repeat.assignments]
            report["workloads"].append({
                "profile": name,
                "tasks": n_tasks,
                "resources": n_res,
                "reproducible_exact": first_ids == repeat_ids,
                "results": comp["rows"],
            })

        if as_json:
            self.stdout.write(json.dumps(report, indent=2))
            return

        self.stdout.write(f"OR-Tools CP-SAT available: {cp_info['available']} ({cp_info['reason']})")
        for wl in report["workloads"]:
            self.stdout.write(f"\n=== Workload {wl['profile']} (reproducible={wl['reproducible_exact']}) ===")
            for row in wl["results"]:
                fb = f" [fallback from {row['fallback_from']}]" if row.get("fallback_from") else ""
                self.stdout.write(
                    f"  {row['solver']:12s} | sched={row['scheduled']:3d}/{row['total_tasks']:3d} | "
                    f"on_time={row['on_time']:3d} | impact={row['total_impact']:5d} | "
                    f"cost={row['total_cost']:7.1f} | bal_std={row['load_balance_stddev']:5.1f}% | "
                    f"{row['elapsed_ms']:7.2f} ms{fb}"
                )
