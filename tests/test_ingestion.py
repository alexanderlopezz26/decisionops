from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier

import pytest
from django.db import connections

from operations import ingestion
from operations.models import Case, ImportBatch, RejectedRecord

HEADER = "external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
ROW = "case-1,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,70,30,open\n"


@pytest.mark.django_db
def test_mixed_import_and_idempotent_retry():
    content = (HEADER + ROW + ROW + ROW.replace("case-1", "case-2").replace(",70,", ",bad,")).encode()
    batch = ingestion.import_csv(content, "mixed.csv")

    assert (batch.valid_count, batch.rejected_count) == (1, 2)
    assert list(RejectedRecord.objects.values_list("row_number", "error_code")) == [
        (3, "duplicate_external_id"), (4, "invalid_impact"),
    ]
    assert ingestion.import_csv(content, "renamed.csv").pk == batch.pk
    assert Case.objects.count() == ImportBatch.objects.count() == 1


@pytest.mark.django_db
def test_collision_between_batches_keeps_original():
    ingestion.import_csv((HEADER + ROW).encode(), "first.csv")
    second = ingestion.import_csv((HEADER + ROW.replace(",70,", ",85,")).encode(), "second.csv")

    assert (second.valid_count, second.rejected_count) == (0, 1)
    assert Case.objects.get().impact == 70


@pytest.mark.django_db
def test_import_rolls_back_if_rejects_cannot_be_saved(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("persistence failed")

    monkeypatch.setattr(RejectedRecord.objects, "bulk_create", fail)
    with pytest.raises(RuntimeError, match="persistence failed"):
        ingestion.import_csv((HEADER + ROW + ROW).encode(), "test.csv")

    assert not Case.objects.exists()
    assert not ImportBatch.objects.exists()


@pytest.mark.django_db
def test_malformed_header_and_encoding_create_no_batch():
    for content in (b"id,unknown\n1,a\n", b"\xff"):
        with pytest.raises(ingestion.ImportError):
            ingestion.import_csv(content, "bad.csv")
    assert not ImportBatch.objects.exists()


@pytest.mark.django_db
def test_deterministic_thousand_case_fixture():
    as_of = datetime(2026, 1, 15, tzinfo=timezone.utc)
    content = ingestion.synthetic_csv(seed=7, count=1000, as_of=as_of)
    assert content == ingestion.synthetic_csv(seed=7, count=1000, as_of=as_of)

    batch = ingestion.import_csv(content, "synthetic.csv")
    assert (batch.valid_count, batch.rejected_count) == (1000, 0)


@pytest.mark.django_db(transaction=True)
def test_concurrent_batches_with_overlapping_ids():
    second = ROW.replace("case-1", "case-2")
    barrier = Barrier(2, timeout=5)

    def load(content):
        try:
            barrier.wait()
            batch = ingestion.import_csv(content.encode(), "concurrent.csv")
            return batch.valid_count, batch.rejected_count
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        counts = list(workers.map(load, [HEADER + ROW + second, HEADER + second + ROW]))
    assert sorted(counts) == [(0, 2), (2, 0)]
    assert Case.objects.count() == 2
