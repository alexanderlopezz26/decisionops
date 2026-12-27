# Datasets Manifest & Real-World Evaluation

DecisionOps keeps large external datasets out of Git (`/data/` is gitignored) and uses reproducible download + SHA-256 verification via `manage.py evaluate_real_dataset`.

## Registered Datasets

| Field | Value |
| --- | --- |
| **Name** | Incident Management Process Enriched Event Log (UCI ML Repository ID 498) |
| **Source** | ServiceNow audit logs from an enterprise IT company (Amaral, Fantinato, Peres — UCI ML Repository) |
| **URL** | `https://archive.ics.uci.edu/static/public/498/incident+management+process+enriched+event+log.zip` |
| **License** | Creative Commons Attribution 4.0 International (**CC BY 4.0**) — commercial and evaluation use permitted with attribution |
| **Download Date** | 2026-12-16 |
| **Archive Size** | 2,400,214 bytes |
| **SHA-256** | `6294e29a311647306bfdfc85783f7df66517c197b9cd49aa5ee36ba9c525d1d6` |
| **Volume** | 141,712 raw event rows consolidated into 24,918 unique incidents across 31+ categories |
| **Restrictions** | Attribution required (CC BY 4.0); archive is cached locally in `data/datasets/` and not redistributed in Git |
| **Usage** | Out-of-distribution operational evaluation of multi-day policies, first-day optimization, explainability, and Monte Carlo stress testing |

## Mapping Rules (Reproducible)

Implemented in [evaluate_real_dataset.py](../operations/management/commands/evaluate_real_dataset.py):

- `external_id`: ServiceNow incident `number` (e.g., `INC0000045`).
- `category`: ServiceNow `category` (missing/`?` mapped to `uncategorized`).
- `created_at`: `opened_at` parsed to UTC.
- `due_at`: `sla_due` when present and valid; otherwise ITIL priority fallback (`1 - Critical`: +4h, `2 - High`: +8h, `3 - Moderate`: +24h, `4 - Low`: +72h).
- `impact`: deterministic mapping from `impact` (`1 - High`: 90, `2 - Medium`: 60, `3 - Low`: 30) plus `priority` bonus (`+10` to `-5`), clamped to `1..100`.
- `estimated_effort_minutes`: active operator touch-time derived from `opened_at` to `resolved_at`/`closed_at`, bounded to `[5, 240]` minutes (fallback `30` min when unresolved).

## Observed Real-Dataset Evaluation (752 Open Incidents, 480 min/day × 10 days)

Command:

```powershell
& .\.venv\Scripts\python.exe manage.py evaluate_real_dataset --settings=config.test_sqlite
```

### Multi-Day Policy Comparison

| Policy | Processed | On Time | SLA Met (%) | Impact Processed | Utilization (%) | Engine (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fifo` v1 | 35 | 1 | 2.9% | 1,990 | 99.9% | 2.02 |
| `weighted` v1 | 53 | 1 | 1.9% | 4,070 | 99.8% | 4.50 |
| **`sla_aware` v1** | **90** | **18** | **20.0%** | **5,445** | **98.9%** | **4.50** |

> **Methodological note on the 18× on-time ratio (`1 -> 18`) and missing SLAs:** In the first 1,000 chronological UCI incidents, **100.0% (1,000 / 1,000)** lacked a valid native `sla_due` timestamp and were imputed using the documented ITIL priority fallback (`4h / 8h / 24h / 72h`). Under severe overload (752 open cases, median derived effort 240 min vs 4,800 min total budget), `weighted` v1 spent capacity on already-breached cases (`urgency = 1.0`) and finished only 1 case on time, whereas `sla_aware` v1 prioritized rescuable cases (`18` on time). This `18 / 1` ratio is a benchmark-specific small-denominator artifact under documented imputation hypotheses, not a general commercial guarantee. See [UNCERTAINTY_CALIBRATION.md](UNCERTAINTY_CALIBRATION.md) for chronological walk-forward backtesting and Wilson 95% confidence intervals.

### First-Day Optimization & Monte Carlo Risk (27.89 ms total)

| Strategy | Cases | Impact | On Time | Minutes Used | MC Fits Budget (%) | MC P90 Minutes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fifo` | 7 | 385 | 1 | 478 / 480 | 52.5% | 543.1 |
| `weighted` | 14 | 1,110 | 1 | 480 / 480 | 55.5% | 527.1 |
| `maximum-impact` | 31 | 2,020 | 13 | 480 / 480 | 50.5% | 506.1 |
| `protect-deadlines` | 27 | 1,635 | 27 | 480 / 480 | 54.0% | 508.7 |
