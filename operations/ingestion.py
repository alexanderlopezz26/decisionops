import csv
import hashlib
import io
import random
from datetime import datetime, timedelta, timezone
from pathlib import PureWindowsPath

from django.db import transaction

from .decision import CaseInput
from .models import AuditEvent, Case, ImportBatch, RejectedRecord

FIELDS = ("external_id", "category", "created_at", "due_at", "impact", "estimated_effort_minutes", "status")
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
SCENARIOS = ("normal", "tight_sla", "long_cases")


class ImportError(ValueError):
    pass


def _timestamp(text):
    try:
        value = datetime.fromisoformat(text)
        if value.utcoffset() is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("invalid_timestamp") from error


def _number(text, minimum, maximum, error_code):
    if not text.isascii() or not text.isdecimal() or len(text) > 9:
        raise ValueError(error_code)
    value = int(text)
    if not minimum <= value <= maximum:
        raise ValueError(error_code)
    return value


def _validate(row):
    if len(row) != len(FIELDS):
        raise ValueError("wrong_field_count")
    values = dict(zip(FIELDS, (item.strip() for item in row)))
    if not all(values.values()):
        raise ValueError("missing_field")
    if any(not value.isprintable() for value in values.values()):
        raise ValueError("invalid_character")
    if len(values["external_id"]) > 80 or len(values["category"]) > 60:
        raise ValueError("field_too_long")
    if values["status"] not in Case.Status.values:
        raise ValueError("invalid_status")
    created_at, due_at = (_timestamp(values[key]) for key in ("created_at", "due_at"))
    if due_at < created_at:
        raise ValueError("invalid_date_order")
    return {
        **values, "created_at": created_at, "due_at": due_at,
        "impact": _number(values["impact"], 0, 100, "invalid_impact"),
        "estimated_effort_minutes": _number(values["estimated_effort_minutes"], 1, 100_000, "invalid_effort"),
    }


def _read_rows(content):
    if len(content) > MAX_BYTES:
        raise ImportError("CSV exceeds the 2 MiB limit.")
    try:
        reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, [])
        if tuple(header) != FIELDS:
            raise ImportError("CSV header must match the documented column order.")
        rows = []
        while len(rows) < MAX_ROWS:
            number = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                return rows
            rows.append((number, row))
        if next(reader, None) is not None:
            raise ImportError("CSV exceeds the 10,000 row limit.")
        return rows
    except (UnicodeDecodeError, csv.Error) as error:
        raise ImportError("CSV must be well-formed UTF-8.") from error


def import_csv(content, source_name, actor=None):
    rows = _read_rows(content)
    checksum = hashlib.sha256(content).hexdigest()
    name = PureWindowsPath(source_name).name
    name = "".join(character for character in name if character.isprintable())[:200] or "upload.csv"
    with transaction.atomic():
        batch, created = ImportBatch.objects.get_or_create(checksum=checksum, defaults={"source_name": name})
        if not created:
            return batch

        rejects = []
        candidates = []
        for number, row in rows:
            try:
                candidates.append((number, _validate(row)))
            except ValueError as error:
                rejects.append(RejectedRecord(batch=batch, row_number=number, error_code=str(error)))

        # Concurrent batches acquire unique keys in the same order. Stable sorting keeps the first row of each ID first.
        for number, values in sorted(candidates, key=lambda candidate: candidate[1]["external_id"]):
            external_id = values.pop("external_id")
            _, inserted = Case.objects.get_or_create(external_id=external_id, defaults={**values, "source_batch": batch})
            if not inserted:
                rejects.append(RejectedRecord(batch=batch, row_number=number, error_code="duplicate_external_id"))

        RejectedRecord.objects.bulk_create(rejects)
        batch.valid_count = len(rows) - len(rejects)
        batch.rejected_count = len(rejects)
        batch.save(update_fields=["valid_count", "rejected_count"])
        AuditEvent.objects.create(actor=actor, action="import_csv", entity_id=batch.pk)
        return batch


def synthetic_cases(*, seed, count, as_of, scenario="normal"):
    if not 1 <= count <= MAX_ROWS or scenario not in SCENARIOS or as_of.utcoffset() is None:
        raise ValueError("Expected 1–10,000 cases, a known scenario and a timezone-aware reference.")
    rng = random.Random(seed)
    for index in range(1, count + 1):
        created = as_of - timedelta(hours=rng.randint(1, 24 * 21))
        due_offset = rng.randint(-24, 24) if scenario == "tight_sla" else rng.randint(-48, 240)
        due = max(created, as_of + timedelta(hours=due_offset))
        effort = rng.randint(45, 300) if scenario == "long_cases" else rng.randint(10, 120)
        yield CaseInput(f"{scenario}-{seed}-{index:05d}", rng.choice(("review", "follow_up", "verification")),
                        created, due, rng.randint(1, 100), effort)


def synthetic_csv(*, seed, count, as_of, scenario="normal"):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(FIELDS)
    for case in synthetic_cases(seed=seed, count=count, as_of=as_of, scenario=scenario):
        writer.writerow((
            case.external_id, case.category, case.created_at.isoformat(), case.due_at.isoformat(),
            case.impact, case.effort, Case.Status.OPEN,
        ))
    return output.getvalue().encode("utf-8")
