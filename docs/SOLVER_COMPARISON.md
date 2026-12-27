# Policy & Solver Comparison (Including Google OR-Tools CP-SAT Investigation)

DecisionOps preserves its exact single-pool engines (0/1 Knapsack DP in `operations/day_planning.py` and Multi-Window Branch-and-Bound in `operations/multi_window.py`) while extending scheduling to multi-resource, skill-, shift-, and dependency-constrained operations (`operations/resource_planner.py`).

## 1. Decision Matrix Across Policies and Solvers

| Engine / Policy | Scope | Hard Constraints | Solution Quality | Runtime (Observed) | Reproducibility | Scalability | Explainability |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **FIFO** (`decision.py` / `resource_planner.py`) | Single-pool & multi-resource | 100% enforced | Baseline arrival order | 0.38–9.60 ms | 100% deterministic | 10,000+ cases | Arrival timestamp + tie-break |
| **Weighted v1** | Single-pool & multi-resource | 100% enforced | Strong impact; weak under heavy SLA breach | 0.35–10.50 ms | 100% deterministic | 10,000+ cases | Per-factor weight breakdown |
| **SLA-Aware v1** | Single-pool & multi-resource | 100% enforced | Separates rescuable vs breached SLAs | 0.34–10.51 ms | 100% deterministic | 10,000+ cases | Rescue slack + value density |
| **0/1 Knapsack DP** (`day_planning.py`) | Single shared day (exact) | Capacity & deadlines | Provably optimal (100%) | ~28 ms (752 cases) | 100% deterministic | <= 1,000 cases × 1,440 min | Exact marginal capacity & counterfactuals |
| **Multi-Window B&B** (`multi_window.py`) | Disjoint interruption gaps | Gaps & deadlines | Provably optimal (100%) | 0.24–0.48 ms p95 (12×4) | 100% deterministic | <= 12 cases × 4 gaps | Exact slot assignment & gap slack |
| **Resource Exact B&B** (`exact_bnb`) | Multi-resource CSP (small) | Skills, shifts, DAG, load | Exact optimum within node bound | 55.51 ms (12×3) | 100% deterministic | <= 16 tasks × 6 resources | Per-task slot + hard-constraint conflict diagnosis |
| **Heuristic + Local Search** (`heuristic_ls`) | Multi-resource CSP (medium/large) | Skills, shifts, DAG, load | Matches exact on 12×3; +53% on-time vs FIFO on 200×12 | 4.90–308.08 ms | 100% deterministic | 200–1,000+ tasks × 20+ resources | Per-task slot + soft score + conflict diagnosis |
| **Google OR-Tools CP-SAT** (`cpsat_adapter.py`, optional) | Large/complex interval CSP | Native `AddNoOverlap` & DAG | Near-optimal / exact with time budget | Seconds-scale setup + solve | Deterministic only with `num_search_workers=1` | Hundreds of intervals | Black-box search; requires post-hoc conflict diagnosis |

## 2. Empirical Benchmark (`manage.py benchmark_solvers --seed 42`)

Measured on Windows AMD64, CPython 3.15.2, Django 6.1.3 (`reproducible_exact=True` verified across all workloads, `hard_violations=0` everywhere):

### Small Workload (12 tasks × 3 resources)
| Solver | Scheduled | On Time | Impact | Cost | Load Balance Std | Runtime |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fifo` | 7 / 12 | 6 | 374 | 643.7 | 25.5% | 0.38 ms |
| `weighted` | 7 / 12 | 5 | 374 | 677.5 | 13.3% | 0.35 ms |
| `sla_aware` | 7 / 12 | 5 | 374 | 673.7 | 11.0% | 0.34 ms |
| `exact_bnb` | 7 / 12 | 6 | 374 | 713.7 | 15.9% | 55.51 ms |
| `heuristic_ls` | 7 / 12 | 6 | 374 | 678.7 | 7.8% | 4.90 ms |

### Medium Workload (40 tasks × 6 resources)
| Solver | Scheduled | On Time | Impact | Cost | Load Balance Std | Runtime |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fifo` | 38 / 40 | 24 | 2,316 | 4,291.2 | 4.9% | 1.64 ms |
| `weighted` | 37 / 40 | 26 | 2,268 | 4,121.2 | 3.5% | 1.62 ms |
| `sla_aware` | 37 / 40 | 26 | 2,250 | 4,106.4 | 6.0% | 1.51 ms |
| `heuristic_ls` | **38 / 40** | **30** | 2,299 | 4,294.7 | 4.7% | 16.07 ms |

### Large Workload (200 tasks × 12 resources)
| Solver | Scheduled | On Time | Impact | Cost | Load Balance Std | Runtime |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fifo` | 88 / 200 | 58 | 5,387 | 9,635.2 | 1.4% | 9.60 ms |
| `weighted` | 105 / 200 | 73 | 7,893 | 10,285.6 | 1.8% | 10.50 ms |
| `sla_aware` | 107 / 200 | 76 | 7,907 | 10,328.0 | 1.5% | 10.51 ms |
| `heuristic_ls` | **113 / 200** | **89** | **8,035** | 10,589.3 | 2.1% | 308.08 ms |

## 3. Why Google OR-Tools CP-SAT Is Optional Rather Than a Mandatory Dependency

1. **CPython 3.15.2 Binary Wheel Incompatibility**: DecisionOps targets CPython 3.15.2 with strict `--only-binary=:all:` portable Windows x64 builds. Verified via `pip index versions ortools`: Google OR-Tools does not publish binary wheels for `cp315`. Making it mandatory would break the portable build or force downgrading Python.
2. **Native Exact Engines Already Excel Where Exactness Fits**: For single-day capacity (0/1 Knapsack DP) and multi-window replanning (Branch-and-Bound, 0.24 ms p95 at 12×4), the native engines are provably optimal, zero-dependency, and sub-millisecond to tens of milliseconds.
3. **Explainability & Conflict Diagnosis**: CP-SAT returns `INFEASIBLE` without domain-level remediation unless additional assumption literals / IIS passes are engineered. DecisionOps's native planner always returns a valid partial plan with zero hard violations plus exact conflict codes (`no_matching_skills`, `cycle_dependency`, `shift_or_window_mismatch`, `deadline_infeasible`, `capacity_exhausted`) and concrete remediation steps.
4. **Clean Extensibility**: `operations/cpsat_adapter.py` implements a real deterministic `CpModel` (`NewOptionalIntervalVar`, `AddNoOverlap`, `num_search_workers=1`, `random_seed=42`) that activates automatically if deployed on a Python runtime where `ortools` is installed, without adding bloat to the core runtime.
