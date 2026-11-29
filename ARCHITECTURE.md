# Architecture

Django views serve JSON and HTML from shared services. The `operations` app contains modules for ingestion, decision, simulation and transport. PostgreSQL persists cases, import history, rejected row metadata, policy versions, simulation inputs and outcomes, and audit events. Ranking and capacity allocation operate on explicit inputs so they can be tested without HTTP or a database. Forms validate inputs for the local JSON and HTML interfaces, keeping the dependency set to Django and its PostgreSQL driver.

Ingestion validates a bounded CSV, then stores cases and row-level errors in one transaction. File checksums identify repeat submissions. A unique external ID prevents collisions across batches. Repeated IDs are rejected and the existing case is preserved. Sorting candidate IDs before insertion gives concurrent batches a consistent lock order. Rejection records store line numbers and validation codes. Import history records the sanitized file name and counts.

FIFO uses case creation time and external ID. The weighted policy uses the same fields as stable tie-breaks. It records the weighted contribution for urgency (40%, falling linearly to zero at seven days), impact (30%, divided by 100), age (20%, capped at 30 days) and effort efficiency (10%, full at 15 minutes or less, zero at 120 minutes or more). Policy weights are versioned. The persisted case inputs and reference timestamp allow the contribution to be traced back to its inputs.

A comparison stores one immutable snapshot of open cases created by the reference time, with one run per policy. Ranking stays fixed over the horizon. The allocator may move past a case that exceeds the day's remaining budget and revisit it the next day. Cases larger than a full day are ineligible. Selected cases complete at the end of their assigned effort within the daily window. Rankings and outcomes are persisted together with the version and audit record in a single transaction.

SLA completion rate uses completed cases as its denominator. Overdue pending cases are tracked at the end of the horizon and contribute to total delay. Wait measures time from creation to work start for completed cases. The 95th percentile uses nearest rank. The long-case measure reports the eligible cases of at least 120 minutes still waiting at the horizon. This keeps the comparison transparent under overload and makes the effect of the effort weight visible.

## Operational queues

A `WorkQueue` publishes one simulation day and one policy version. `WorkItem` links the simulation allocation to the live case and copies the planned effort and SLA deadline from the snapshot. Publishing locks the comparison and then open case rows in primary-key order. It skips cases already closed or reserved and reports the excluded count. Repeating the same publication returns the existing queue. PostgreSQL enforces one queue per comparison day and one active work item per case across queues.

Operators can take available work, return their work, defer it with a reason, or record actual minutes and complete it. Taking, returning, deferring and completing use the same case lock as publication. Completion records the actual timestamp, closes the case and writes an audit event in the same transaction. It removes the closed case from future simulations. Deferral frees its reservation for a fresh plan. Queue reporting uses the frozen SLA deadline and compares planned and actual minutes over the same completed cases.

## Security and scope

Database constraints enforce identifiers and relationships. Django sessions and CSRF protect the interface and API. Every account is a trusted operator in a single local workspace. Size limits, strict parsing and validation protect ingestion. The CSV export prefixes formula-like strings for safer spreadsheet use. The simulator never modifies backlog status. Deploying beyond loopback would require a production security configuration and a separate authorization review.
