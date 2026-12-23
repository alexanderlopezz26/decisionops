# Scheduling Architecture, Benchmarks & Feature Documentation

## 1. Local-First Design Positioning

DecisionOps is engineered as a **local-first, deterministic** operational workload scheduler, simulator, and execution audit platform powered by Django, PostgreSQL 18, and exact optimization algorithms:

| Dimension | Cloud-Only Enterprise OR Suites | **DecisionOps (Local-First)** |
| --- | --- | --- |
| **UX & Accessibility** | Developer-only SDKs or complex enterprise modules | **Self-service web UI + JSON API + Windows portable launcher** |
| **Explainability** | Opaque scoring or post-hoc narratives | **Deterministic per-case solver justifications & counterfactuals** |
| **What-If & Risk** | Static single-point plans | **Capacity sensitivity (-20%..+20%) + Monte Carlo stress test calibrated from actuals** |
| **Execution model** | External cloud dependency | **100% local/self-hosted PostgreSQL**, zero paid APIs |

### Key Capabilities Delivered

- **`sla_aware` v1 Policy**: Resolves the classic weighted-scoring defect where already-breached cases crowd out rescuable at-risk cases (lifting SLA met from 4.12% to 22.00% on synthetic seed-7 and from 1.9% to 20.0% on real UCI ServiceNow incidents).
- **Solver-Grounded Explainability & Counterfactuals**: Explains why every case entered or was excluded from a day plan (capacity, deadline infeasibility, or displacement margin) without LLM hallucinations.
- **Capacity Sensitivity, Historical Calibration & Monte Carlo Stress Test**: Uses recorded `WorkItem.actual_minutes / planned_minutes` per category to quantify real execution risk (budget-fit probability, P50/P90/P95 effort, P10 worst-case on-time count).
- **Exact Branch-and-Bound Multi-Window Replanning**: Cuts p95 latency from **96.58 ms** (8 cases × 3 windows) to **0.24 ms** (12 cases × 4 windows) while preserving 100% exact optimality verified against an independent permutation oracle.
- **Real Public Dataset Evaluation**: Validated against 24,918 real ServiceNow incidents (UCI #498, CC BY 4.0). See [DATASETS.md](DATASETS.md).

---

## 2. Implemented Features

### 2.1 SLA-Aware Policy (`operations/decision.py`)

- **Problem**: `weighted` v1 failed to distinguish rescuable at-risk cases (`slack >= 0`) from already-breached cases (`slack < 0`), causing breached cases with high age to crowd out rescuable SLAs.
- **How it works**: `SLA_AWARE` v1 (`sla_rescue=0.55`, `impact=0.20`, `value_density=0.15`, `age=0.10`) assigns `sla_rescue = 0.0` to breached cases (`due_at - as_of - effort < 0`) and `0.50..1.00` to rescuable cases scaled by remaining slack, combined with fractional-knapsack value density (`impact / effort`).
- **Measured Gains**:
  - Synthetic `normal` seed-7: SLA met **4.12% → 22.00%** (5.3×), impact **7,652 → 7,890** (+3.1%), engine 7.2–8.7 ms.
  - Synthetic `long_cases` seed-7: SLA met **0.0% → 26.83%**, impact **3,426 → 3,632** (+6.0%).
  - Real UCI ServiceNow (752 open): SLA met **1.9% → 20.0%** (18× on-time cases), impact **4,070 → 5,445** (+33.8%), processed **53 → 90** (+69.8%), engine **4.39 ms**.
- **Usage**: Automatically included in all new simulations (UI tabs, CSV export, queue publication, replanning preview, and `/api/v1/simulations/{id}/`).

### 2.2 Explainability, Counterfactuals, Sensitivity & Monte Carlo (`operations/analytics.py`)

- **Problem**: Coordinators lacked visibility into *why* cases entered or were excluded from optimal first-day plans, how marginal capacity affects impact, and how likely a tightly packed schedule is to overflow in practice.
- **How it works**:
  - `explain_day_plan()`: emits exact solver reasons for selected cases (SLA margin, impact density) and counterfactuals for top excluded cases (`exceeds_capacity`, `deadline_impossible`, `zero_impact`, `displaced_by_objective` with minimum extra minutes required).
  - `capacity_sensitivity()`: evaluates `-20%, -10%, 0%, +10%, +20%` capacity perturbations with marginal impact per added minute.
  - `historical_effort_calibration()` + `simulate_plan_risk()`: runs 200 deterministic LogNormal Monte Carlo trials (fixed seed `42`) calibrated from completed `WorkItem` actual/planned ratios per category (falling back transparently to ±20% CV when history is absent).
- **API**: `GET /api/v1/simulations/{id}/day-plan/?objective=maximum-impact|protect-deadlines&capacity=<int>` (session-authenticated, read-only).
- **UI**: Integrated directly into [day_planning.html](../templates/day_planning.html) without cluttering the backlog or simulation list.

### 2.3 Exact Branch-and-Bound Multi-Window Solver (`operations/multi_window.py`)

- **Problem**: Exhaustive DFS explored 87,381 prefixes (p95 = 96.58 ms) at 8 cases × 3 windows, preventing larger interruption replans.
- **How it works**: Precomputes suffix sorted efforts, descending impacts, and impact/effort densities to compute sound upper bounds (max additional count + fractional knapsack impact bound) and lower bounds on required minutes for tie-breaking. Prunes only branches strictly unable to improve `best_score`, preserving exact optimality and deterministic tie-breaking.
- **Limits Raised**: Expanded safely from **8 cases × 3 windows** to **12 cases × 4 windows**.
- **Measured Gains**: Worst-case p95 dropped from **96.582 ms** (8×3) to **0.48 ms** (12×3 tight-capacity) and **0.24 ms** (12×4 open-ties) — **>200×–960× speedup**. Verified 100% against the independent permutation oracle in [test_multi_window.py](../tests/test_multi_window.py).

## 3. Security, Governance & Limitations

- **Zero new dependencies**: Pure Python standard library + existing Django 6.1.3 / PostgreSQL 18.7 stack.
- **Human-in-the-loop preserved**: Analytics, sensitivity, counterfactuals, and replanning previews are strictly read-only. Publishing a queue still requires explicit authenticated, CSRF-protected operator POST and rechecks live availability and shared capacity locks.
- **Honest limits**: Monte Carlo uses default ±20% effort uncertainty until at least 3 completed items per category exist in `WorkItem`. UCI dataset evaluation maps missing `sla_due` via documented ITIL priority defaults.
