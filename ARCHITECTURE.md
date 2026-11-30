# Architecture

Django views serve JSON and HTML from shared services. The `operations` app contains modules for ingestion, decision, simulation and transport. PostgreSQL persists cases, import history, rejected row metadata, policy versions, simulation inputs and outcomes, and audit events. Ranking and capacity allocation operate on explicit inputs so they can be tested without HTTP or a database. Forms validate inputs for the local JSON and HTML interfaces, keeping the dependency set to Django and its PostgreSQL driver.

Ingestion validates a bounded CSV, then stores cases and row-level errors in one transaction. File checksums identify repeat submissions. A unique external ID prevents collisions across batches. Repeated IDs are rejected and the existing case is preserved. Sorting candidate IDs before insertion gives concurrent batches a consistent lock order. Rejection records store line numbers and validation codes. Import history records the sanitized file name and counts.

FIFO uses case creation time and external ID. The weighted policy uses the same fields as stable tie-breaks. It records the weighted contribution for urgency (40%, falling linearly to zero at seven days), impact (30%, divided by 100), age (20%, capped at 30 days) and effort efficiency (10%, full at 15 minutes or less, zero at 120 minutes or more). Policy weights are versioned. The persisted case inputs and reference timestamp allow the contribution to be traced back to its inputs.

A comparison stores one immutable snapshot of open cases created by the reference time, with one run per policy. Ranking stays fixed over the horizon. The allocator may move past a case that exceeds the day's remaining budget and revisit it the next day. Cases larger than a full day are ineligible. Selected cases complete at the end of their assigned effort within the daily window. Rankings and outcomes are persisted together with the version and audit record in a single transaction.

SLA completion rate uses completed cases as its denominator. Overdue pending cases are tracked at the end of the horizon and contribute to total delay. Wait measures time from creation to work start for completed cases. The 95th percentile uses nearest rank. The long-case measure reports the eligible cases of at least 120 minutes still waiting at the horizon. This keeps the comparison transparent under overload and makes the effect of the effort weight visible.

## First-day capacity planning

The [architecture map](architecture-map.html) traces the first-day path. The planner reads `SimulationComparison.input_snapshot` and reuses the allocator for FIFO and Weighted. Maximum impact solves a 0/1 knapsack with effort as the cost and impact as the value. Protect deadlines considers cases in due-date order and keeps the best (count, impact) for each exact elapsed minute. Both methods scan minutes in descending order for each case to prevent reuse. The score arrays take O(capacity) memory, the reconstruction tables take O(cases × capacity) memory, and the dynamic programming steps take O(cases × capacity) time. Capacity is limited to 1,440 minutes and the day planner to 1,000 cases.

Optimized publication is an authenticated, CSRF-protected POST at the saved capacity. It locks the comparison and the live case rows, checks the selected cases against the snapshot, and commits the selected run, queue, work items and audit event atomically. Same-objective retries return the existing queue. The deadline check uses the later of the reference and publication times. It establishes feasibility at publication time within the model. Actual starts and completions depend on operators.

## Operational queues

The operator view compares planned and logged sequence for the same set of completed queue items. It computes the two orderings before filters and pagination so they remain queue-wide. Sorting completion timestamps uses item ID to break ties. The number that changed position describes recorded order, and the capacity reservation continues to use the published schedule.

Publication locks the comparison and then takes a PostgreSQL transaction advisory lock for the shared pool before locking case rows in primary-key order. It checks the frozen half-open intervals `[simulated finish − planned minutes, simulated finish)` against queued, in-progress and completed work across comparisons. A deferral releases its interval. An overlap rejects the new queue and its audit event atomically, including any new optimized run. Existing queues retain their historical intervals. A new index on simulation finish bounds the range lookup. All publishing writers must use the service and PostgreSQL's default READ COMMITTED isolation. The interval check governs the published schedule. Work claims and recorded execution remain operator-driven.

A `WorkQueue` publishes one simulation day and one policy version. `WorkItem` links the simulation allocation to the live case and copies the planned effort and SLA deadline from the snapshot. FIFO and Weighted skip cases already closed or reserved and report the excluded count. Optimized publication rejects an unavailable or changed selection to preserve the reviewed plan. Repeating the same publication returns the existing queue. PostgreSQL enforces one queue per comparison day and one active work item per case across queues.

Operators can take available work, return their work, defer it with a reason, or record actual minutes and complete it. Taking, returning, deferring and completing use the same case lock as publication. Completion records the actual timestamp, closes the case and writes an audit event in the same transaction. It removes the closed case from future simulations. Deferral frees its reservation for a fresh plan. Queue reporting uses the frozen SLA deadline and compares planned and actual minutes over the same completed cases.

### Replanning preview

The authenticated queue preview reads its published items, live case fields and shared reservations in one database statement. It derives the free intervals after an operator-selected resume time by merging overlapping reservations and clipping to the original day. The widest whole-minute gap remains the default budget. Only open, deferred cases from that queue without an active reservation can enter the alternative. The snapshot is the recorded state at the time of the read. A preview creates no work items, runs or audit events.

The optional [multi-window solver](operations/multi_window.py) assigns each case to one free interval or leaves it pending. All eligible cases are released by the preview time. Within a fixed interval assignment, packing from the start preserves feasibility. For Protect deadlines, swapping adjacent deadlines into earliest-first order preserves feasibility, so the solver can use that order without losing an optimum. Maximum impact uses FIFO within a window since feasibility depends on total duration. The search tries earlier windows before later windows and pending last, keeping the first result on equal objective and effort. The bounds of eight cases and three intervals give at most 65,536 complete assignments before feasibility checks.

For a pending case whose deadline falls in the published day, the SLA check tests whether its duration fits into any free interval before the deadline. This is a per-case feasibility check. Multiple individually feasible cases may compete for the same interval.

## Security and scope

Database constraints enforce identifiers and relationships. Django sessions and CSRF protect the interface and API. Every account is a trusted operator in a single local workspace. Size limits, strict parsing and validation protect ingestion. The CSV export prefixes formula-like strings for safer spreadsheet use. The simulator never modifies backlog status. Deploying beyond loopback would require a production security configuration and a separate authorization review.

The application checks declared CSV request size before Django's CSRF form parsing and validates the file separately. Django's loopback development server is the supported transport. An ASGI server, reverse proxy or remote deployment would also need request limits at its own boundary.

| Trust boundary and asset | Threat | Control and evidence |
| --- | --- | --- |
| Browser to Django, operator session | Spoofing, cross-site actions, disclosure | Password validation, authenticated views and CSRF. Tests cover anonymous and invalid-token requests. Shared-workspace visibility is an explicit local assumption. |
| CSV to importer and spreadsheet export | Resource exhaustion, tampering and formula evaluation | Early request limit, file and row validation, database uniqueness and safe CSV cell handling. Tests check parser ordering, reimports and the export format. |
| Work queue to PostgreSQL | Concurrent tampering, conflicting claims and repudiation | Transactional case locks, state constraints and actor-linked audit records. PostgreSQL concurrency checks are required for the full local verification. |
| Local persistence and development tools | Credential disclosure, unauthorized code execution or loss of work | Dedicated database roles, private backups, hash-locked wheels, reviewed tools and isolated verification. App data and development credentials stay outside Git. |
