# DecisionOps — Operational Planning, Resource Optimization & Decision Intelligence

[![DecisionOps CI](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/decisionops)](https://github.com/alexanderlopezz26/decisionops/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.15](https://img.shields.io/badge/Python-3.15.2-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/alexanderlopezz26/decisionops/releases/latest)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DecisionOps** is a local-first **Django** and **PostgreSQL 18** platform that helps operations coordinators plan real workloads under capacity, time, staffing, skill, shift, dependency, and SLA constraints. It supports policy and solver comparison, scenario stress testing, chronological uncertainty calibration, operational connectors, explicit plan approval, work distribution, and planned-vs-actual execution auditing. It ships with **full ES / EN internationalization** and a self-contained Windows x64 portable package.

---

## Key Capabilities

| Module | Description |
| --- | --- |
| **Configurable Planning Model & Profiles** | Domain profiles (`itsm-operations`, `field-service`, `backoffice-claims`, plus UI-configurable custom profiles), profile-driven Case creation/editing (`/cases/new/`, `/cases/{id}/`), `Team` and full `Resource` editing (shifts, capacity, load cap, skills, hourly cost, weekdays, blackout windows, exclusions), and backlog filtering by priority, work type, and required skill. |
| **Resource Planning & Conflict Diagnosis** | Deterministic engine strictly separating **hard constraints** (skills, shifts, blackouts, capacity, DAG dependencies with cycle detection, optional strict SLA) from **tunable soft preferences** (impact, SLA protection, load balance, cost, preference). Includes a visual multi-resource schedule timeline, valid partial schedules (`hard_violations = 0`), exact conflict diagnosis, and **explicit hypothetical alternatives** without silently relaxing hard rules. |
| **Policy & Solver Comparison** | Preserves `FIFO`, `weighted`, `sla_aware` v1, exact 0/1 knapsack day planning, and multi-window **Branch-and-Bound** (**0.24 ms p95** on 12×4), adding `exact_bnb`, `heuristic_ls`, and an optional **Google OR-Tools CP-SAT** adapter (`operations/cpsat_adapter.py`). |
| **Scenario Lab & Integrated What-If** | One-click operational presets, grouped parameter controls, and **persistent saved scenarios (`SavedScenario`)** for side-by-side comparison of absences, capacity, shifts, durations, task bursts, deadlines, costs, and constraints; plan stability, stochastic stress tests (`lognormal`, `gamma`, `triangular`, `uniform` + Poisson arrivals), and direct What-If slider integration. |
| **Uncertainty Calibration & Backtesting** | Chronological walk-forward backtesting (`lognormal`, `gamma`, `empirical`, `simple_moving_avg`, `simple_planned`) with P90 Pinball loss, coverage + 95% Wilson confidence intervals, SLA Brier score, and strict separation between `real_operations` and `dataset_benchmark`. |
| **Operational Connectors** | **CSV & Excel (`.xlsx`)** mapped importer with UI-managed `ColumnMappingPreset`s, downloadable sample `.xlsx` (`/decision-center/connectors/sample.xlsx`), and dry-run preview; **REST API**, **HMAC-SHA256 Webhooks**, **ServiceNow**, and **Jira** connectors with bounded exponential retry/backoff (`429/502/503/504`), connection probe, live read-only pull, incremental cursors, `change_log` diff viewer, idempotency, and external write-back blocked by default. |
| **Execution Queue & Decision Center** | End-to-end `/decision-center/` workflow (import → resources → compare solvers → scenario lab → approve & publish → track compliance) with cross-queue KPI overview (actual SLA, mean resolution time, plan stability, effort variance), execution CSV export (`/work-queues/{id}/export/`), queue approval, reassignment, comments & incidents (`WorkItemLog`), and SLA breach reasons. |
| **Windows x64 Portable & PG 18.7 Cold-Start** | Self-contained `DecisionOps-Portable-Windows-x64.zip` bundling CPython 3.15.2, native WebView2 tray launcher (`DecisionOps.exe`), hardened Windows PostgreSQL 18.7 cold-start recovery (`CREATE_NEW_PROCESS_GROUP` + `CREATE_BREAKAWAY_FROM_JOB`, `pg_isready`, deferred WSGI migrations), and explicit infrastructure error classification (`service_stopped`, `starting_up`, `invalid_credentials`, `unreachable_timeout`, `incompatible_version`). |

---

## Architecture

```mermaid
flowchart LR
    Launcher["Windows Tray Launcher\n(DecisionOps.exe + WebView2)"] --> Django["Django Web UI, Decision Center & /api/v1/\n(ES/EN + CSRF + CSP)"]
    Browser["Browser / App Window"] <--> Django
    Django --> Engine["Optimization & Resource Planning\ndecision.py · day_planning.py · multi_window.py · resource_planner.py"]
    Django --> Lab["Scenarios, Explainability & Calibration\nanalytics.py · scenario_lab.py · calibration.py"]
    Django --> Ops["Connectors, Execution Queue & Audit\ningestion.py · connectors.py · work_queue.py · replanning.py"]
    Engine & Lab & Ops <--> PG[("PostgreSQL 18.7+\nTransactions, Locks & Audit")]
```

Detailed technical documentation:
- [ARCHITECTURE.md](ARCHITECTURE.md) and offline map [architecture-map.html](architecture-map.html)
- Policy & solver comparison (including Google OR-Tools CP-SAT analysis): [docs/SOLVER_COMPARISON.md](docs/SOLVER_COMPARISON.md)
- Uncertainty calibration, chronological backtesting & SLA assumptions: [docs/UNCERTAINTY_CALIBRATION.md](docs/UNCERTAINTY_CALIBRATION.md)
- Multi-window benchmark: [docs/MULTI_WINDOW_BENCHMARK.md](docs/MULTI_WINDOW_BENCHMARK.md)
- Dataset manifest & UCI ServiceNow evaluation: [docs/DATASETS.md](docs/DATASETS.md)
- Product research & capabilities: [docs/PRODUCT_RESEARCH_AND_FEATURES.md](docs/PRODUCT_RESEARCH_AND_FEATURES.md)

---

## Verified Empirical Results

Validated on reproducible synthetic fixtures, multi-resource benchmarks (`manage.py benchmark_solvers --seed 42`), and **24,918 real ServiceNow incidents** (UCI #498, CC BY 4.0):

| Benchmark | Baseline | Measured Result | Methodological Note |
| --- | ---: | ---: | --- |
| **Synthetic `normal` (seed 7)** — SLA met | 4.12% (`weighted`) | **22.00%** (`sla_aware` v1) | +17.9 pp across 1,000 synthetic cases |
| **Synthetic `long_cases` (seed 7)** — SLA met | 0.00% (`weighted`) | **26.83%** (`sla_aware` v1) | +26.8 pp under long-duration workload |
| **UCI ServiceNow (752 open)** — SLA met | 1 / 53 (1.9%, `weighted`) | **18 / 90 (20.0%, `sla_aware`)** | 18× ratio (`1 → 18`) is sensitive to a small baseline denominator and 100% ITIL SLA imputation; **not a general commercial claim** |
| **UCI ServiceNow** — Total impact | 4,070 (`weighted`) | **5,445** (`sla_aware` v1) | +33.8% within the same 10 days × 480 min horizon |
| **Multi-resource `large_200x12` (seed 42)** | 58 on time (`fifo`) | **89 on time** (`heuristic_ls`, 308 ms) | +53% on-time completions, 0 hard violations, 100% reproducible |
| **Multi-window replanning (p95)** | 96.58 ms (8×3 brute force) | **0.24 ms** (12×4 Branch-and-Bound) | 100% exact optimal verified against permutation oracle |
| **UCI chronological backtest (970 cases)** | 31.74 P90 Pinball (`simple_planned`) | **12.12–13.10** (`empirical`/`gamma`/`lognormal`) | 58.7–61.8% P90 Pinball loss reduction; 79–84% empirical coverage (stress interval, not guarantee) |

---

## Quick Start — Windows Portable (No Installation)

1. Download **`DecisionOps-Portable-Windows-x64.zip`** and its `.sha256` checksum from [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases/latest).
2. Extract the full folder and run **`DecisionOps.exe`**.
3. Configure your local or remote PostgreSQL 18.7+ profile in the first-run wizard (credentials are encrypted per-user with Windows DPAPI).

---

## Quick Start — Development from Source

Requires **CPython 3.15** and **PostgreSQL 18.7+** (see [.env.example](.env.example)):

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip --isolated install --only-binary=:all: --require-hashes -r requirements-windows.lock
.\.venv\Scripts\python.exe manage.py check_local_database
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Reproducible verification and benchmark commands:

```powershell
.\scripts\verify.ps1 -OfflineTests
.\.venv\Scripts\python.exe manage.py benchmark_solvers --settings=config.test_sqlite
.\.venv\Scripts\python.exe manage.py calibrate_uncertainty --dataset --settings=config.test_sqlite
.\.venv\Scripts\python.exe manage.py evaluate_real_dataset --settings=config.test_sqlite
```

---

## REST API (`/api/v1/`)

Session-authenticated with Django CSRF protection on writes (or `X-DecisionOps-Signature` HMAC-SHA256 on inbound webhooks):

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/cases/` and `/api/v1/cases/{id}/` | Backlog and case details (`status`, `category`, `due_before`) |
| `GET`, `POST` | `/api/v1/imports/` and `/api/v1/imports/{id}/` | Import history, idempotent CSV upload, and paginated rejections |
| `GET`, `POST` | `/api/v1/simulations/` and `/api/v1/simulations/{id}/` | Policy comparisons, metrics, and policy versions |
| `GET` | `/api/v1/simulations/{id}/results/` and `/export/` | Rankings and scheduled CSV (`?policy=fifo`, `weighted`, `sla_aware`) |
| `GET` | `/api/v1/simulations/{id}/day-plan/` and `/what-if/` | Optimal day plan, counterfactuals, sensitivity, risk, and live What-If |
| `GET`, `POST` | `/api/v1/resources/` | Human resource capacity, shifts, skills, and cost management |
| `POST` | `/api/v1/resource-plan/` | Resource-constrained optimization with hard/soft separation and conflict diagnosis |
| `POST` | `/api/v1/scenario-lab/` | Baseline vs Scenario comparison, plan stability, and stochastic stress testing |
| `GET` | `/api/v1/calibration/` | Chronological walk-forward calibration for live operations (`real_operations`) |
| `POST` | `/api/v1/connectors/{id}/webhook/` | Idempotent HMAC-SHA256 verified inbound webhook ingestion |
| `GET`, `POST` | `/api/v1/ui-preferences/` | Persisted local language (ES/EN) and theme preferences |

---

## Testing, Backup & CI

- **CI (`.github/workflows/ci.yml`)**: runs **Ruff**, **Bandit SAST (`-lll -q`)**, `pip check`, Python compilation, PowerShell parsing, Django checks/migrations against **PostgreSQL 18**, full `pytest` suite with **≥80% coverage** (including concurrency tests), deterministic policy benchmark smoke test, and Windows x64 portable smoke tests.
- **Verified backup**: pair `pg_dump --format=custom` with `manage.py recovery_manifest` to verify table row counts and digests before and after restore.
- **Web / Docker HTTPS deployment**: behind a TLS reverse proxy (Render, AWS ALB, Nginx, or Cloudflare), set `DECISIONOPS_HTTPS_ONLY=1`, `DECISIONOPS_ALLOWED_HOSTS=<your-domain>`, and `DATABASE_URL=postgresql://...` (supports `${PORT:-8000}`; defaults to `0` for local portable runs).

See [CHANGELOG.md](CHANGELOG.md) and [SECURITY.md](SECURITY.md). Released under the [MIT License](LICENSE).
