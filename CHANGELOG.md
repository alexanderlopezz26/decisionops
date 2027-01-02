# Changelog

All notable changes to **DecisionOps** are documented in this file. Prebuilt Windows x64 portable archives are published under [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases).

## v0.6.1 — 2027-01-01

### Fixed
- **WebView2 HTTP 4xx/5xx Overlay Handling (`launcher/Program.cs`)**: restricted the generic `"Local connection interrupted"` overlay to genuine network failures (`args.HttpStatusCode == 0`), allowing HTTP 503 structured PostgreSQL/DPAPI recovery pages and HTTP 403/404 views to render directly inside the native desktop window.
- **DPAPI Quarantine Recovery Diagnostics & Cold-Start Logging (`operations/cluster.py`, `decisionops_server.py`)**: initialized server file logging before environment/cluster bootstrap so cold-start PostgreSQL 18.7 startup diagnostics and DPAPI quarantine events are captured without leaking secrets, and added an explicit `dpapi_unreadable` error classification with bilingual ES/EN recovery guidance.
- **Complete ES/EN Operational Planning Flash & Form Messages (`operations/static/operations/i18n.js`, `tests/test_i18n_and_recovery.py`)**: translated 38 operational planning, connector, scenario lab, and form validation messages into Spanish with automated regression coverage.
- **Container Reverse-Proxy HTTPS Headers (`Dockerfile`)**: configured `waitress-serve` with `--trusted-proxy=* --trusted-proxy-count=1 --trusted-proxy-headers='x-forwarded-proto x-forwarded-for'` so `DECISIONOPS_HTTPS_ONLY=1` behind TLS reverse proxies (e.g., Render) does not trigger HTTPS redirect loops.

### Added
- **Supply Chain & Release Integrity (`.github/workflows/release.yml`, `scripts/build_portable_windows.ps1`, `SECURITY.md`)**: added CycloneDX 1.5 SBOM generation (`DecisionOps-sbom.cdx.json`) and GitHub Actions build provenance attestation (`actions/attest-build-provenance`), dynamically populated runtime versions plus Windows SmartScreen verification notes in `README-PORTABLE.txt`, and updated supported version metadata in `SECURITY.md`.

## v0.6.0 — 2027-01-02

### Added
- **Configurable Operational Planning Model (`0006_operational_planning_models.py`, `operations/profiles.py`)**: added `PlanningProfile` (`itsm-operations`, `field-service`, `backoffice-claims`), `Team`, `Resource`, `WorkItemLog`, `ColumnMappingPreset`, `ConnectorConfig`, `SyncRun`, and backward-compatible operational attributes on `Case`, `WorkQueue`, and `WorkItem`.
- **Resource- & Skill-Constrained Planning (`operations/resource_planner.py`, `operations/cpsat_adapter.py`, `manage.py benchmark_solvers`)**: enforces hard constraints (skills, shifts, blackouts, capacity, max daily cases, DAG dependencies with cycle detection, optional strict SLA) separately from weighted soft objectives (impact, SLA, load balance, cost, preference), always returning a valid partial schedule plus structured conflict diagnostics and remediation recommendations. Added `exact_bnb`, `heuristic_ls`, and optional Google OR-Tools CP-SAT adapter (documented in `docs/SOLVER_COMPARISON.md`).
- **Scenario & Simulation Laboratory (`operations/scenario_lab.py`)**: full Baseline vs Scenario comparison with capacity, staffing, shift, duration, burst arrival, deadline, priority, cost, and constraint perturbations; plan stability score; duration sensitivity sweeps; multi-distribution stress testing (`lognormal`, `gamma`, `triangular`, `uniform` + Poisson arrivals); and direct workflow integration from the Day Planning What-If slider (`/simulations/{id}/day-plan/apply-what-if/`).
- **Chronological Uncertainty Calibration (`operations/calibration.py`, `manage.py calibrate_uncertainty`)**: walk-forward backtesting comparing `lognormal`, `gamma`, `empirical`, `simple_moving_avg`, and `simple_planned` with Pinball P90 loss, 95% Wilson CIs, cohort breakdowns, SLA Brier score, explicit non-guarantee disclaimers, strict separation of `real_operations` vs `dataset_benchmark`, and transparent UCI ServiceNow SLA imputation audit (`docs/UNCERTAINTY_CALIBRATION.md`).
- **Operational Connectors (`operations/connectors.py`)**: pure-Python `.xlsx`/CSV mapped importer with reusable `ColumnMappingPreset`, generic REST API, HMAC-SHA256 inbound webhook receiver (`/api/v1/connectors/{id}/webhook/`), and ServiceNow / Jira connectors with incremental sync cursors, change detection, idempotency, SSRF/HTTPS validation, and outbound write-back strictly blocked by default.
- **Enhanced Execution Queue & Decision Center (`/decision-center/`, `operations/planning_views.py`)**: unified 6-stage Decision Center UI (`Overview`, `Resources`, `Scenario Lab`, `Calibration`, `Connectors`), profile-driven Case CRUD (`/cases/new/`, `/cases/{id}/`), custom `PlanningProfile` creation, full `Resource` editing (weekdays, blackout windows, exclusions), backlog filtering by priority/work type/skill, tunable soft-constraint weights, visual multi-resource schedule timeline, explicit hypothetical conflict resolution alternatives, persistent `SavedScenario` comparisons (`0007_saved_scenario.py`) with 1-click presets, reusable `ColumnMappingPreset` UI & sample `.xlsx` download, bounded HTTP retry/backoff (`429/502/503/504`) + live connection probe/pull + `SyncRun` change-log viewer, cross-queue KPI overview with mean resolution time, planned-vs-actual execution CSV export (`/work-queues/{id}/export/`), REST endpoints, and full ES/EN translations.

### Fixed
- **Windows PostgreSQL 18.7 Cold-Start Recovery & Error Taxonomy (`operations/cluster.py`, `decisionops_server.py`, `operations/views.py`, `operations/middleware.py`, `launcher/Program.cs`)**: replaced conflicting `CREATE_NO_WINDOW | DETACHED_PROCESS` flags with `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB` (with fallback), added `pg_isready` readiness checks and stale `postmaster.pid` diagnostics, classified database errors explicitly (`service_stopped`, `starting_up`, `invalid_credentials`, `unreachable_timeout`, `incompatible_version`) across `/healthz/`, HTTP 503 recovery, and System Diagnostics without leaking credentials, extended cold-boot grace window in the tray launcher, and applied deferred WSGI migrations automatically once PostgreSQL recovers.
- **Recovery Manifest Decimal Support (`recovery_manifest.py`)**: added `Decimal` JSON encoding for new monetary fields.

## v0.5.1 — 2026-12-26

### Security
- Added bounded rate limiting (`429 Too Many Requests`) to `/remote-auth/` and restricted unauthenticated remote writes to `/api/v1/ui-preferences/`.
- Fixed concurrent last-administrator race condition in `toggle_user_active()` and `change_user_role()` by locking all active admin rows with `select_for_update()`, and handled `IntegrityError` cleanly in `create_workspace_user()`.
- Enabled `CSRF_COOKIE_HTTPONLY = True` and standardized `DECISIONOPS_HTTPS_ONLY=1` (`SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS with preload, `Permissions-Policy`, `Cross-Origin-Opener-Policy`).
- Added `DATABASE_URL` PostgreSQL parsing (default `sslmode=require` for remote hosts), `DECISIONOPS_ALLOWED_HOSTS` / `RENDER_EXTERNAL_HOSTNAME`, WhiteNoise `CompressedStaticFilesStorage`, and `${PORT:-8000}` support in `Dockerfile`.
- Added idempotent `manage.py bootstrap_web` (prevents open `/setup/` hijacking on fresh cloud deployments), live What-If capacity API (`/api/v1/simulations/{id}/day-plan/what-if/`) + interactive slider (`planner.js`) with skeleton shimmer, downloadable CSV template (`/imports/template/`), Bandit SAST in CI, and optional `.github/workflows/deploy-web.yml`.
- Added 1-click realistic operational backlog loader (`/imports/load-sample/`) and optimal day-plan CSV export (`/simulations/{id}/day-plan/export/`) with full ES/EN translations.
- Added bounded brute-force rate limiting (`429`) on `/login/`, opt-in 1-click Demo Operator sign-in (`DECISIONOPS_DEMO_MODE=1`, `/demo-login/` with non-staff `demo_operator` and unusable password), public sandbox privacy notice, and 3-step quick-start guide on `login.html`.
- Redesigned dark-navy header controls with an integrated 3-state segmented appearance control (System / Light / Dark), synchronous zero-FOUC `theme.js`, and circular `document.startViewTransition()` clip-path reveal; fixed WCAG AA dark-mode primary button contrast and eliminated 84–114px mobile horizontal overflow.
- Hardened `Dockerfile` (non-root `appuser`, Waitress WSGI server, `.dockerignore`) and required explicit secrets in `docker-compose.yml`.

## v0.5.0 — 2026-12-26

### Performance
- Single-pass DP table evaluation (`day_plans_for_capacities`) for `capacity_sensitivity()` (-20%..+20%), reducing 12–14 redundant DP runs per request to a single DP build with identical optimal plans.
- Precomputed LogNormal parameters `(mu, sigma)` and float deadline offsets in `simulate_plan_risk()`, removing `timedelta` allocations from the 200-trial Monte Carlo inner loop.
- Moved CPU policy ranking/allocation outside `transaction.atomic()` in `compare_backlog()`, added `CONN_MAX_AGE=60` + `CONN_HEALTH_CHECKS=True`, and indexed `AuditEvent(action, entity_id, -id)`.

### Added / Improved
- Added multi-environment support: zero-config SQLite mode (`DECISIONOPS_DB_ENGINE=sqlite` / `DATABASE_URL`), `Dockerfile`, `docker-compose.yml`, and cross-document CSS View Transitions.

## v0.4.1 — 2026-12-23

### Added
- MIT `LICENSE`, `SECURITY.md`, `.gitattributes`, Ruff configuration in `pyproject.toml`, and automated tag-triggered Windows x64 portable release workflow (`.github/workflows/release.yml`).
- Explicit build-time guard in `scripts/build_portable_windows.ps1` preventing internal development documents or `.github` metadata from entering the portable payload.
- Bilingual `README.md` (Spanish) and `README.en.md` (English) with Mermaid architecture diagram, verified `/api/v1/` endpoints, and empirical UCI ServiceNow benchmark results.

### Improved
- Added `ruff check .` to CI and updated `actions/upload-artifact` to `v7`.

## v0.4.0 — 2026-12-18

### Added / Improved
- Full ES / EN internationalization across the Django UI, localized HTTP 503 recovery, and native Windows tray launcher (`DecisionOps.exe`).

## v0.3.0 — 2026-12-17

### Added / Improved
- `sla_aware` v1 policy (5.3× SLA met on synthetic seed-7; 18× on-time cases on real UCI ServiceNow incidents).
- Solver-grounded explainability & counterfactuals, capacity sensitivity (-20%..+20%), calibrated LogNormal Monte Carlo risk simulation, and exact Branch-and-Bound multi-window replanning (0.24 ms p95 on 12 cases × 4 windows).
- Self-contained Windows x64 portable package (`DecisionOps-Portable-Windows-x64.zip`).
