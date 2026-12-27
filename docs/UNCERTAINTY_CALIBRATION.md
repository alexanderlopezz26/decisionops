# Uncertainty Calibration, Backtesting & Benchmark Transparency

## 1. Core Principle: No Guaranteed Forecasts

DecisionOps Monte Carlo and quantile outputs (`P50`, `P90`, `P95`, budget-fit probability) are **empirical stress-test intervals conditioned on observed historical residuals or explicit variance assumptions**. They are never presented as guaranteed predictions.

## 2. Strict Separation of Data Sources

| Source Tag | Origin | Purpose |
| --- | --- | --- |
| `real_operations` | Completed `WorkItem` records (`actual_minutes`, `planned_minutes`, `completed_at`) inside the live workspace | Live operational calibration & execution risk stress-testing |
| `dataset_benchmark` | Public UCI ServiceNow Incident Management dataset (ID 498, CC BY 4.0) | Offline methodology & out-of-distribution research evaluation |

Dataset benchmark statistics are never silently blended into live operational risk calibration.

## 3. Chronological Walk-Forward Backtesting (`operations/calibration.py`)

Command:

```powershell
& .\.venv\Scripts\python.exe manage.py calibrate_uncertainty --dataset --settings=config.test_sqlite
```

Methodology:
1. Sort completed observations strictly by `(completed_at, external_id)` to prevent any future leakage.
2. Reserve an initial chronological warm-up window.
3. For each subsequent task `i`, fit candidate models strictly on past observations `[0..i)` (using group-specific history when `n >= 5`, otherwise global history) and evaluate out-of-sample on `i`:
   - `lognormal` (method-of-moments mean ratio & CV)
   - `gamma` (method-of-moments + Wilson-Hilferty quantile approximation)
   - `empirical` (non-parametric empirical quantiles of `actual / planned`)
   - `simple_moving_avg` (trailing 10-case mean ratio baseline)
   - `simple_planned` (naive 1.0× planned effort point estimate)
4. Score every model on **MAE**, **RMSE**, **MAPE**, **Pinball Loss (P50 / P90 / P95)**, **Empirical Coverage with 95% Wilson Score Confidence Intervals**, **SLA Brier Score**, and **per-group cohort breakdown**.

### Observed UCI ServiceNow Walk-Forward Audit (1,000 Chronological Incidents, 970 Out-of-Sample)

- **Native `sla_due` present**: `0 / 1,000`
- **Missing or invalid `sla_due` imputed via ITIL priority defaults**: **`1,000 / 1,000 (100.0%)`** (`1 - Critical`: +4h, `2 - High`: +8h, `3 - Moderate`: +24h, `4 - Low`: +72h).
- **Effort assumption**: Active touch-time approximated from `resolved_at - opened_at` (`raw_min // 10` when `> 240`, clamped to `[5, 240]` min; unresolved fallback `30` min).

| Model | MAE (min) | Pinball P90 | P90 Coverage | 95% Wilson CI | SLA Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`empirical`** | 59.37 | **12.12** | 79.2% | `[76.5%, 81.6%]` | 0.7280 |
| **`gamma`** | 74.30 | 12.63 | **83.5%** | `[81.0%, 85.7%]` | **0.7275** |
| **`lognormal`** | 76.92 | 13.10 | 80.9% | `[78.3%, 83.3%]` | 0.7278 |
| `simple_moving_avg` | **46.74** | 20.14 | 66.8% | `[63.8%, 69.7%]` | 0.7330 |
| `simple_planned` | 60.34 | 31.74 | 29.3% | `[26.5%, 32.2%]` | 0.7330 |

Key finding: Calibrated probabilistic models reduce P90 Pinball loss by **58.7%–61.8%** relative to naive planned estimates (`31.74 -> 12.12..13.10`), while still showing empirical under-coverage (~79–84% vs nominal 90%) due to non-stationary incident regime shifts—reinforcing why continuous chronological monitoring and confidence intervals are essential.

## 4. Transparent Reproduction & Explanation of the "18×" UCI Benchmark Result

Reproduced via:

```powershell
& .\.venv\Scripts\python.exe manage.py evaluate_real_dataset --settings=config.test_sqlite --no-download
```

On the 752 incidents open at the 75th-percentile reference timestamp (`2016-03-02T12:23:00Z`) under a `480 min/day × 10 days` (4,800 min) budget:
- `fifo` v1: 35 processed, **1 on time** (2.9%), 1,990 impact
- `weighted` v1: 53 processed, **1 on time** (1.9%), 4,070 impact
- `sla_aware` v1: 90 processed, **18 on time** (20.0%), 5,445 impact

**Why the ratio equals 18× — and why it is NOT a general commercial claim:**
1. **Small-denominator sensitivity**: The multiplier is `18 / 1 = 18×` because `weighted` v1 rescued only a single case on time under extreme backlog saturation (`752` open cases, median derived effort `240 min`, total backlog far larger than the 4,800-minute horizon).
2. **Algorithmic mechanism**: `weighted` v1 assigns full urgency (`1.0`) plus age weight to already-breached cases (`slack < 0`), spending almost all capacity on overdue long cases. `sla_aware` v1 sets `sla_rescue = 0.0` for already-breached cases and combines remaining slack with value density (`impact / effort`), rescuing 18 on-time cases and completing 90 shorter/higher-density cases.
3. **Dataset modeling hypotheses**: All 1,000 evaluated incidents lacked native `sla_due` values and used deterministic ITIL priority defaults (`4h/8h/24h/72h`) plus derived touch-time bounds `[5, 240]` min. Results in live operations depend on true operational SLA definitions, effort accuracy, and arrival load.
