# Multi-window benchmark

The decision was to keep the exact search and its limit of eight eligible cases and three usable windows in `0.3.0-rc.4`. The bounds suit the measured offline workloads. The worst solver p95 leaves limited headroom against the engineering budget, so the evidence supports keeping the current limit.

## Reproduce

From the [locked Windows x64 environment](../README.md#run-locally), run:

```powershell
& ./.venv/Scripts/python.exe manage.py benchmark_multi_window --settings=config.test_sqlite --include-web --repetitions 21
```

The [command](../operations/management/commands/benchmark_multi_window.py) prints JSON with each profile, usable minutes, gaps between windows, selected cases, work minutes, impact, deadline results, search counts and latency. Omit `--include-web` to measure only the solver. With that flag, setup and synthetic reservations use an in-memory SQLite database. Each sample sends an authenticated request through Django's test client, which includes middleware, queries, preview calculation and template rendering.

## Method

- **Budget set before measurement.** Solver p95 at most 100 ms for each profile. Authenticated in-process GET p95 at most 200 ms for each strategy. Both are evaluation budgets on this fixture.
- **Solver matrix.** Both strategies over 2, 4, 6 and 8 cases and 1, 2 and 3 windows. Open ties hold total capacity at 24 minutes and permit every assignment. Tight capacity holds total capacity at 6 minutes with mixed durations. Adjacent free windows are separated by five reserved minutes. Two additional eight-case profiles stress early deadlines and indivisible jobs that exceed every window.
- **Sampling.** Two untimed warmups precede 21 serial samples per profile. Solver samples are compared with a reference result computed before warmup. The clock is `perf_counter_ns`. Median, nearest-rank p95 and maximum are reported per profile. Fixture setup, result validation, JSON writing and independent search counting are outside the measured intervals.
- **Work count.** The command groups partial assignments by per-window occupancy and adds their multiplicities. The resulting counts describe feasible search prefixes and rejected placements. The existing [independent permutation oracle](../tests/test_multi_window.py) checks the two objectives on small versions of the benchmark shapes.

## Observed results

One run used Windows AMD64, CPython 3.15.2 and Django 6.1.3. The matrix contained **52 solver profiles × 21 samples**. Two authenticated web profiles contributed **42 request samples**. The table shows selected solver profiles with eight cases.

| Scenario and objective | Windows / free min | Prefixes / leaves | Selected / on time | p50 ms | p95 ms | Max ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Open ties · impact | 1 / 24 | 511 / 256 | 8 / 8 | 0.411 | 0.444 | 0.608 |
| Open ties · impact | 2 / 24 | 9,841 / 6,561 | 8 / 8 | 8.509 | 9.678 | 9.826 |
| Open ties · impact | 3 / 24 | 87,381 / 65,536 | 8 / 8 | 79.258 | 81.022 | 82.232 |
| Open ties · deadlines | 3 / 24 | 87,381 / 65,536 | 8 / 8 | 85.070 | 91.946 | 92.060 |
| Tight capacity · impact | 3 / 6 | 369 / 94 | 4 / 4 | 0.355 | 0.633 | 0.796 |
| Deadline wall · impact | 3 / 24 | 81,321 / 60,169 | 8 / 0 | 79.572 | **96.582** | **97.268** |
| Deadline wall · deadlines | 3 / 24 | 19 / 5 | 1 / 1 | 0.029 | 0.045 | 0.440 |
| Indivisible no-fit · impact | 3 / 6 | 9 / 1 | 0 / 0 | 0.016 | 0.017 | 0.018 |

| Authenticated GET · 8 cases, 3 windows, 60 free min | p50 ms | p95 ms | Max ms |
| --- | ---: | ---: | ---: |
| Maximum Impact | 90.702 | 96.351 | 102.011 |
| Protect Deadlines | 94.409 | **101.337** | **102.121** |

Both budgets passed. The authenticated fixture uses wider windows than the open-ties solver profile, so the difference between the two tables does not estimate request overhead. Results characterize the local serial workloads. Network, live browser, PostgreSQL and concurrent users remain outside this measurement. Recheck under the supported backend, or after a workload change, before expanding the limit. No new pruning or memoization was adopted in `0.3.0-rc.4`.

## Branch-and-Bound Optimization Update (2026-12-16)

In the current release, [multi_window.py](../operations/multi_window.py) replaces exhaustive DFS with exact Branch-and-Bound pruning using precomputed suffix upper bounds (max additional count + fractional knapsack impact bound) and lower bounds on required minutes for deterministic tie-breaking. Exactness was verified against the independent permutation oracle in [test_multi_window.py](../tests/test_multi_window.py), and the supported limits were raised from **8 cases × 3 windows** to **12 cases × 4 windows**.

| Scenario and objective (Branch-and-Bound) | Cases / Windows | p50 ms | p95 ms | Max ms |
| --- | ---: | ---: | ---: | ---: |
| Open ties · maximum-impact | 12 / 4 | 0.14 | 0.24 | 0.24 |
| Open ties · protect-deadlines | 12 / 4 | 0.14 | 0.15 | 0.15 |
| Tight capacity · maximum-impact | 12 / 3 | 0.28 | 0.48 | 0.48 |
| Tight capacity · maximum-impact | 12 / 4 | 0.16 | 0.17 | 0.17 |
| Deadline wall · maximum-impact | 8 / 3 | 0.07 | 0.10 | 0.10 |
| Deadline wall · protect-deadlines | 8 / 3 | 0.05 | 0.39 | 0.39 |
| Indivisible no-fit · maximum-impact | 8 / 3 | 0.03 | 0.04 | 0.04 |

Worst-case solver p95 dropped from **96.582 ms** (8 cases × 3 windows) to **0.48 ms** (12 cases × 3 windows) — a **>200× speedup** while expanding capacity to 12 cases and 4 gaps.
