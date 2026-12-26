# DecisionOps — Operational Workload Scheduling, SLA Simulation & Execution Audit

[![DecisionOps CI](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/decisionops)](https://github.com/alexanderlopezz26/decisionops/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.15](https://img.shields.io/badge/Python-3.15.2-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/alexanderlopezz26/decisionops/releases/latest)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DecisionOps** is a local-first **Django** and **PostgreSQL 18** platform that helps operations coordinators decide which cases fit into a capacity-constrained workday, compare scheduling policies (`FIFO`, `weighted`, and `sla_aware`), inspect deterministic per-case solver explanations (*counterfactuals*), publish shared work queues, and audit actual execution. It ships with **full ES / EN internationalization** and a self-contained Windows x64 portable package.

---

## Key Capabilities

| Module | Description |
| --- | --- |
| **Auditable CSV Ingestion** | Idempotent batch import (up to 2 MiB / 10,000 rows) with row-level validation and paginated rejection details (`invalid_impact`, etc.). |
| **Policy Simulation** | Deterministic comparison of `FIFO`, `weighted`, and **`sla_aware` v1** (distinguishing rescuable at-risk cases from already-breached cases) with volume, SLA, and impact metrics. |
| **Exact Optimization & Replanning** | Exact 0/1 knapsack day planning and multi-window **Branch-and-Bound** replanning (**0.24 ms p95** on 12 cases × 4 windows vs. 96.58 ms brute force). |
| **Explainability & Risk Analytics** | Deterministic counterfactuals for excluded cases, capacity sensitivity (`-20%` to `+20%`), and calibrated **LogNormal Monte Carlo** stress testing from recorded actuals. |
| **Shared Queue & Traceability** | Transactional daily queue publication (PostgreSQL row locks), `WorkItem` claim/return/defer/complete lifecycle, and `recovery_manifest` backup verification. |
| **Windows x64 Portable Build (ES / EN)** | Self-contained `DecisionOps-Portable-Windows-x64.zip` bundling embedded CPython 3.15.2 and a native WebView2 system-tray launcher (`DecisionOps.exe`). |

---

## Architecture

```mermaid
flowchart LR
    Launcher["Windows Tray Launcher\n(DecisionOps.exe + WebView2)"] --> Django["Django Web UI & /api/v1/\n(ES/EN + CSRF + CSP)"]
    Browser["Browser / App Window"] <--> Django
    Django --> Engine["Scheduling & Optimization\ndecision.py · day_planning.py · multi_window.py"]
    Django --> Analytics["Explainability & Risk\nanalytics.py (Counterfactuals + Monte Carlo)"]
    Django --> Queue["Execution & Audit\ningestion.py · work_queue.py · replanning.py"]
    Engine & Analytics & Queue <--> PG[("PostgreSQL 18\nTransactions, Locks & Audit")]
```

See [ARCHITECTURE.md](ARCHITECTURE.md), the offline architecture map in [architecture-map.html](architecture-map.html), the multi-window benchmark in [docs/MULTI_WINDOW_BENCHMARK.md](docs/MULTI_WINDOW_BENCHMARK.md), the dataset manifest in [docs/DATASETS.md](docs/DATASETS.md), and feature documentation in [docs/PRODUCT_RESEARCH_AND_FEATURES.md](docs/PRODUCT_RESEARCH_AND_FEATURES.md).

---

## Verified Empirical Results

Validated on reproducible synthetic fixtures and **24,918 real ServiceNow incidents** (UCI #498, CC BY 4.0):

| Benchmark | `weighted` Policy | `sla_aware` v1 Policy | Gain |
| --- | ---: | ---: | ---: |
| **Synthetic `normal` (seed 7)** — SLA met | 4.12% | **22.00%** | **5.3×** |
| **Synthetic `long_cases` (seed 7)** — SLA met | 0.00% | **26.83%** | **+26.8 pp** |
| **Real UCI ServiceNow (752 open)** — SLA met | 1.90% | **20.00%** | **18× on-time cases** |
| **Real UCI ServiceNow** — Total impact | 4,070 | **5,445** | **+33.8%** |
| **Multi-window replanning (p95)** | 96.58 ms (8×3 brute force) | **0.24 ms (12×4 Branch-and-Bound)** | **100% exact optimal** |

---

## Quick Start — Windows Portable (No Installation)

1. Download **`DecisionOps-Portable-Windows-x64.zip`** and its `.sha256` checksum from [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases/latest).
2. Extract the full folder and run **`DecisionOps.exe`**.
3. Configure your local or remote PostgreSQL 18 profile in the first-run wizard (credentials are encrypted per-user with Windows DPAPI).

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

Generate a demo CSV and run the offline SQLite test suite:

```powershell
.\.venv\Scripts\python.exe manage.py generate_cases data/demo-cases.csv --seed 7
.\scripts\verify.ps1 -OfflineTests
```

---

## REST API (`/api/v1/`)

Session-authenticated with Django CSRF protection on writes (25 items per page):

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/cases/` and `/api/v1/cases/{id}/` | Backlog and case details (`status`, `category`, `due_before` filters) |
| `GET`, `POST` | `/api/v1/imports/` and `/api/v1/imports/{id}/` | Import history, idempotent CSV upload, and paginated rejections |
| `GET`, `POST` | `/api/v1/simulations/` and `/api/v1/simulations/{id}/` | Policy comparisons, metrics, and policy versions |
| `GET` | `/api/v1/simulations/{id}/results/` and `/export/` | Rankings and scheduled CSV (`?policy=fifo`, `weighted`, `sla_aware`) |
| `GET` | `/api/v1/simulations/{id}/day-plan/` | Optimal day plan, counterfactuals, sensitivity, and Monte Carlo risk |
| `GET`, `POST` | `/api/v1/ui-preferences/` | Persisted local language (ES/EN) and theme preferences |

---

## Testing, Backup & CI

- **CI (`.github/workflows/ci.yml`)**: runs **Ruff**, `pip check`, Python compilation, PowerShell parsing, Django checks/migrations against **PostgreSQL 18**, full `pytest` suite with **≥80% coverage** (including concurrency tests), deterministic policy benchmark smoke test, and Windows x64 portable smoke tests.
- **Verified backup**: pair `pg_dump --format=custom` with `manage.py recovery_manifest` to verify table row counts and digests before and after restore.
- **Web / Docker HTTPS deployment**: behind a TLS reverse proxy (Render, AWS ALB, Nginx, or Cloudflare), set `DECISIONOPS_HTTPS_ONLY=1`, `DECISIONOPS_ALLOWED_HOSTS=<your-domain>`, and `DATABASE_URL=postgresql://...` (supports `${PORT:-8000}`; defaults to `0` for local portable runs). Includes `manage.py bootstrap_web --seed-sample`, live What-If capacity slider (`/api/v1/simulations/{id}/day-plan/what-if/`), downloadable CSV template (`/imports/template/`), Bandit SAST in CI, and `.github/workflows/deploy-web.yml`.

See [CHANGELOG.md](CHANGELOG.md) and [SECURITY.md](SECURITY.md). Released under the [MIT License](LICENSE).
