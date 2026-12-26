# Changelog

All notable changes to **DecisionOps** are documented in this file. Prebuilt Windows x64 portable archives are published under [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases).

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
