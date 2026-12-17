# Product Research, Prioritization & Feature Documentation

## 1. Market & Competitor Analysis

Sources consulted (2025–2026): official product documentation (Timefold, Nextmv, FICO), G2 / Capterra / Gartner peer reviews, technical communities (Reddit), and Operations Research literature on SLA-aware scheduling.

| Dimension | Nextmv (DecisionOps) | Timefold (ex-OptaPlanner) | FICO Decision Management | DecisionOps (This Project) |
| --- | --- | --- | --- | --- |
| **Core Focus** | DecisionOps CI/CD for custom OR models | Constraint solver for routing & shift scheduling | Enterprise credit/risk rules + optimization | Local-first SLA workload scheduling, simulation & execution audit |
| **UX / Barrier** | Developer SDK/CLI; requires coding | Java/Kotlin developer-centric | Steep learning curve; fragmented modules | Self-service web UI + JSON API + Windows portable |
| **Explainability** | Experiment diffs; custom per model | Score analysis / constraint justification logs | Rule tracing (enterprise) | Deterministic per-case justification + counterfactuals for excluded cases |
| **What-If & Risk** | Scenario testing framework | Replanning patches | Simulation (enterprise tier) | Instant capacity sensitivity (-20%..+20%) + Monte Carlo stress test calibrated from actuals |
| **Pricing** | Usage-based cloud tiers | Apache 2.0 core + paid Enterprise scaling | High custom enterprise contracts | $0 local/self-hosted, zero paid APIs |
| **Recurring Market Pain Points** | Requires engineering team | Enterprise profiling/scaling paywalled | High TCO, rigid rules | Addresses black-box distrust, rigid scoring, and deterministic blind spots |

### Market-Driven Opportunities Prioritized

- **P0 — `sla_aware` v1 Policy**: Fixed the documented defect where `weighted` v1 gave identical maximum urgency to already-breached cases and rescuable at-risk cases (4.12% SLA met in normal seed-7, 1.9% on real UCI ServiceNow incidents).
- **P1 — Solver-Grounded Explainability & Counterfactuals**: Directly answers the #1 complaint in G2/Capterra/Reddit scheduling reviews ("why was this chosen, why was that dropped, what would change it?") without post-hoc LLM hallucinations.
- **P1 — Capacity Sensitivity, Historical Calibration & Monte Carlo Stress Test**: Uses recorded `WorkItem.actual_minutes / planned_minutes` per category to quantify real execution risk (budget-fit probability, P50/P90/P95 effort, P10 worst-case on-time count).
- **P1 — Exact Branch-and-Bound Multi-Window Replanning**: Eliminated exponential brute-force bottleneck, cutting p95 from **96.58 ms** (8 cases × 3 windows) to **0.24 ms** (12 cases × 4 windows) while preserving 100% exact optimality verified against the independent permutation oracle.
- **P2 — Real Public Dataset Evaluation**: Validated against 24,918 real ServiceNow incidents (UCI #498, CC BY 4.0). See [DATASETS.md](DATASETS.md).
- **P3 (Excluded per Ponytail)**: Custom rule DSL editor, LLM explanation wrapper, multi-tenant cloud billing — omitted to preserve zero-dependency reliability and deterministic auditability.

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
