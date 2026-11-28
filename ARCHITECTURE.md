# Architecture

Django views serve JSON and HTML from shared services. PostgreSQL persists cases, import history, rejected row metadata, policy versions, simulation inputs and outcomes, and audit events. Ranking and capacity allocation operate on explicit inputs so they can be tested without HTTP or a database.

Ingestion validates a bounded CSV, then stores cases and row-level errors in one transaction. File checksums identify repeat submissions. A unique external ID prevents collisions across batches. A repeated ID with different data is rejected. Rejection records store only row numbers and validation codes.

FIFO uses case creation time and external ID. Weighted scoring records the normalized inputs and the contribution from each weight. The evaluation runs both policies over the same immutable snapshot, reference time and daily capacity. Cases are indivisible. The allocator may move on to the next case that fits the remaining daily budget. Cases larger than the entire daily budget are counted separately.

Database constraints enforce identifiers and relationships. Django handles session authentication and CSRF. Upload size limits and CSV export handling protect the import and export boundaries.
