# DecisionOps

DecisionOps is a local operations tool for importing synthetic cases, inspecting invalid rows, ranking the backlog and comparing capacity allocation policies. It models a coordinator's workflow from CSV intake to an exportable work queue.

The project uses a Django monolith with PostgreSQL. The weighted policy is an evaluation hypothesis. The same cases, reference time and capacity will be used to evaluate both policies.

See [the project plan](PROJECT_PLAN.md), [architecture](ARCHITECTURE.md) and [current status](TASKS.md). Local setup and demo instructions will be added as the application becomes runnable.
