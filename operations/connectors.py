"""Operational connector architecture: CSV/Excel mapping, REST API, Webhooks, ServiceNow, and Jira."""
from __future__ import annotations

import base64
import csv
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import io
import ipaddress
import json
import os
from pathlib import PureWindowsPath
import re
import time
import urllib.error
from urllib.parse import urlencode, urlsplit
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, Case, ColumnMappingPreset, ConnectorConfig, ImportBatch, PlanningProfile, SyncRun
from .profiles import validate_custom_fields

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED = 12 * 1024 * 1024
MAX_SYNC_ROWS = 10_000

DEFAULT_SERVICENOW_STATUS_MAP = {
    "1": Case.Status.OPEN,
    "2": Case.Status.OPEN,
    "3": Case.Status.OPEN,
    "new": Case.Status.OPEN,
    "in progress": Case.Status.OPEN,
    "on hold": Case.Status.OPEN,
    "active": Case.Status.OPEN,
    "6": Case.Status.CLOSED,
    "7": Case.Status.CLOSED,
    "resolved": Case.Status.CLOSED,
    "closed": Case.Status.CLOSED,
    "canceled": Case.Status.CLOSED,
}

DEFAULT_SERVICENOW_SLA_HOURS = {
    "1 - critical": 4,
    "1": 4,
    "critical": 4,
    "2 - high": 8,
    "2": 8,
    "high": 8,
    "3 - moderate": 24,
    "3": 24,
    "medium": 24,
    "4 - low": 72,
    "4": 72,
    "low": 72,
}

DEFAULT_JIRA_PRIORITY_IMPACT = {
    "highest": 95,
    "blocker": 100,
    "critical": 95,
    "high": 80,
    "medium": 60,
    "low": 35,
    "lowest": 20,
}

_CELL_COL_RE = re.compile(r"^([A-Z]+)")


def _col_index(cell_ref: str) -> int:
    match = _CELL_COL_RE.match(cell_ref or "")
    if not match:
        return 0
    col = 0
    for ch in match.group(1):
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return max(0, col - 1)


def read_xlsx_rows(content: bytes) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Parse the first worksheet of an .xlsx archive in pure Python with strict size bounds."""
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("Excel file exceeds the 2 MiB limit.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(content), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid .xlsx archive.") from exc

    with zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > MAX_XLSX_UNCOMPRESSED:
            raise ValueError("Excel archive exceeds maximum safe uncompressed size.")

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            raw_ss = zf.read("xl/sharedStrings.xml")
            if b"<!DOCTYPE" in raw_ss or b"<!ENTITY" in raw_ss:
                raise ValueError("XML DTD declarations are not allowed in Excel files.")
            root = ET.fromstring(raw_ss)
            for si in root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [node.text or "" for node in si.iter() if node.tag.endswith("}t") or node.tag == "t"]
                    shared_strings.append("".join(parts))

        sheet_candidates = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        if not sheet_candidates:
            raise ValueError("Excel file contains no worksheet.")
        raw_sheet = zf.read(sheet_candidates[0])
        if b"<!DOCTYPE" in raw_sheet or b"<!ENTITY" in raw_sheet:
            raise ValueError("XML DTD declarations are not allowed in Excel files.")

        sheet_root = ET.fromstring(raw_sheet)
        parsed_rows: list[list[str]] = []
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_map: dict[int, str] = {}
            max_idx = -1
            for cell in row_el:
                if not (cell.tag.endswith("}c") or cell.tag == "c"):
                    continue
                idx = _col_index(cell.attrib.get("r", "")) if cell.attrib.get("r") else max_idx + 1
                max_idx = max(max_idx, idx)
                c_type = cell.attrib.get("t", "")
                val_text = ""
                if c_type == "inlineStr":
                    val_text = "".join(
                        t.text or "" for t in cell.iter() if t.tag.endswith("}t") or t.tag == "t"
                    )
                else:
                    v_node = next((ch for ch in cell if ch.tag.endswith("}v") or ch.tag == "v"), None)
                    if v_node is not None and v_node.text is not None:
                        if c_type == "s":
                            try:
                                val_text = shared_strings[int(v_node.text)]
                            except (ValueError, IndexError):
                                val_text = ""
                        else:
                            val_text = v_node.text
                row_map[idx] = val_text.strip()
            if max_idx >= 0:
                row_vals = [row_map.get(i, "") for i in range(max_idx + 1)]
                if any(row_vals):
                    parsed_rows.append(row_vals)
            if len(parsed_rows) > MAX_SYNC_ROWS + 1:
                raise ValueError(f"Excel file exceeds the {MAX_SYNC_ROWS:,} row limit.")

    if not parsed_rows:
        raise ValueError("Excel worksheet is empty.")
    header = [h.strip() for h in parsed_rows[0]]
    data_rows = [(idx + 2, row) for idx, row in enumerate(parsed_rows[1:])]
    return header, data_rows


def build_sample_xlsx_bytes() -> bytes:
    """Generate a valid minimal .xlsx sample workbook in pure Python for mapped Excel import testing."""
    rows = [
        ["external_id", "category", "created_at", "due_at", "impact", "estimated_effort_minutes", "status", "priority", "required_skills", "dependencies"],
        ["XLS-OPS-001", "payments", "2026-06-01T08:00:00Z", "2026-06-01T14:00:00Z", "90", "45", "open", "critical", "payments;tier2", ""],
        ["XLS-OPS-002", "security", "2026-06-01T08:15:00Z", "2026-06-01T15:00:00Z", "85", "60", "open", "high", "security;network", ""],
        ["XLS-OPS-003", "logistics", "2026-06-01T08:30:00Z", "2026-06-01T16:30:00Z", "70", "30", "open", "medium", "logistics", "XLS-OPS-001"],
    ]
    cols = "ABCDEFGHIJ"

    def _xml_escape(val: str) -> str:
        return (
            val.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    sheet_rows = []
    for r_idx, row in enumerate(rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            ref = f"{cols[c_idx]}{r_idx}"
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{_xml_escape(val)}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Backlog" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def _parse_iso_or_common_dt(raw: str | datetime | None, fallback: datetime | None = None) -> datetime:
    if isinstance(raw, datetime):
        return raw.astimezone(dt_timezone.utc) if raw.utcoffset() is not None else raw.replace(tzinfo=dt_timezone.utc)
    text = str(raw or "").strip()
    if not text:
        if fallback is not None:
            return fallback
        raise ValueError("invalid_timestamp")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone(dt_timezone.utc) if dt.utcoffset() is not None else dt.replace(tzinfo=dt_timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=dt_timezone.utc)
        except ValueError:
            continue
    raise ValueError("invalid_timestamp")


def _parse_list_field(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip().lower() for x in raw if str(x).strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    sep = ";" if ";" in text else ("," if "," in text else "|")
    return [part.strip().lower() for part in text.split(sep) if part.strip()]


def _parse_dep_list(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    sep = ";" if ";" in text else ("," if "," in text else "|")
    return [part.strip() for part in text.split(sep) if part.strip()]


def _normalize_case_record(raw: dict, *, defaults: dict | None = None, profile: PlanningProfile | None = None) -> dict:
    d = defaults or {}
    ext_id = str(raw.get("external_id") or "").strip()
    if not ext_id or len(ext_id) > 80 or not ext_id.isprintable():
        raise ValueError("invalid_external_id")

    category = str(raw.get("category") or d.get("category") or "general").strip()[:60]
    if not category or not category.isprintable():
        raise ValueError("invalid_category")

    now = timezone.now()
    created_at = _parse_iso_or_common_dt(raw.get("created_at"), fallback=now)
    priority = str(raw.get("priority") or d.get("priority") or Case.Priority.MEDIUM).strip().lower()
    if priority not in Case.Priority.values:
        priority = Case.Priority.MEDIUM

    sla_minutes_raw = raw.get("sla_target_minutes")
    sla_minutes = None
    if sla_minutes_raw not in (None, ""):
        try:
            sla_minutes = max(1, int(float(sla_minutes_raw)))
        except ValueError as exc:
            raise ValueError("invalid_sla") from exc

    if raw.get("due_at") not in (None, ""):
        due_at = _parse_iso_or_common_dt(raw.get("due_at"))
    else:
        fallback_min = sla_minutes or (
            (profile.schema_config or {}).get("sla_minutes_by_priority", {}).get(priority)
            if profile
            else DEFAULT_SERVICENOW_SLA_HOURS.get(priority, 24) * 60
        ) or 1440
        due_at = created_at + timedelta(minutes=int(fallback_min))
        sla_minutes = sla_minutes or int(fallback_min)

    if due_at < created_at:
        raise ValueError("invalid_date_order")

    try:
        impact = int(float(raw.get("impact") if raw.get("impact") not in (None, "") else d.get("impact", 50)))
    except ValueError as exc:
        raise ValueError("invalid_impact") from exc
    if not 0 <= impact <= 100:
        raise ValueError("invalid_impact")

    try:
        effort = int(float(
            raw.get("estimated_effort_minutes")
            if raw.get("estimated_effort_minutes") not in (None, "")
            else d.get("estimated_effort_minutes", 30)
        ))
    except ValueError as exc:
        raise ValueError("invalid_effort") from exc
    if not 1 <= effort <= 100_000:
        raise ValueError("invalid_effort")

    status = str(raw.get("status") or d.get("status") or Case.Status.OPEN).strip().lower()
    if status not in Case.Status.values:
        raise ValueError("invalid_status")

    try:
        cost = Decimal(str(raw.get("cost") if raw.get("cost") not in (None, "") else d.get("cost", "0.00")))
        if cost < 0:
            raise ValueError("invalid_cost")
    except InvalidOperation as exc:
        raise ValueError("invalid_cost") from exc

    work_type = str(raw.get("work_type") or d.get("work_type") or "incident").strip()[:40] or "incident"
    skills = _parse_list_field(raw.get("required_skills"))
    deps = _parse_dep_list(raw.get("dependencies"))
    constraints = raw.get("constraints") if isinstance(raw.get("constraints"), dict) else {}
    custom_raw = raw.get("custom_fields") if isinstance(raw.get("custom_fields"), dict) else {}
    custom_fields = validate_custom_fields(profile, custom_raw) if profile and custom_raw else custom_raw

    return {
        "external_id": ext_id,
        "category": category,
        "created_at": created_at,
        "due_at": due_at,
        "impact": impact,
        "estimated_effort_minutes": effort,
        "status": status,
        "work_type": work_type,
        "priority": priority,
        "sla_target_minutes": sla_minutes,
        "cost": cost,
        "required_skills": skills,
        "dependencies": deps,
        "constraints": constraints,
        "custom_fields": custom_fields,
        "profile": profile,
    }


def import_mapped_tabular(
    content: bytes,
    source_name: str,
    *,
    preset: ColumnMappingPreset | None = None,
    column_map: dict[str, str] | None = None,
    defaults: dict | None = None,
    profile: PlanningProfile | None = None,
    actor=None,
    dry_run: bool = False,
) -> dict:
    """Import CSV or Excel (.xlsx) using a reusable column mapping preset with optional dry-run."""
    is_xlsx = source_name.lower().endswith(".xlsx") or content[:2] == b"PK"
    if is_xlsx:
        header, rows = read_xlsx_rows(content)
    else:
        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError("CSV exceeds the 2 MiB limit.")
        reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = [h.strip() for h in next(reader, [])]
        if not header:
            raise ValueError("CSV header is empty.")
        rows = []
        for idx, row in enumerate(reader, start=2):
            if len(rows) >= MAX_SYNC_ROWS:
                raise ValueError(f"CSV exceeds the {MAX_SYNC_ROWS:,} row limit.")
            rows.append((idx, row))

    effective_map = dict(preset.column_map) if preset else {}
    if column_map:
        effective_map.update(column_map)
    effective_defaults = dict(preset.defaults) if preset else {}
    if defaults:
        effective_defaults.update(defaults)
    active_profile = profile or (preset.profile if preset else None)

    header_index = {name.lower(): idx for idx, name in enumerate(header)}
    canonical_fields = (
        "external_id", "category", "created_at", "due_at", "impact", "estimated_effort_minutes",
        "status", "work_type", "priority", "sla_target_minutes", "cost", "required_skills", "dependencies",
    )

    normalized_rows = []
    rejections = []
    for row_num, cells in rows:
        raw = {}
        for target in canonical_fields:
            source_col = effective_map.get(target, target)
            col_idx = header_index.get(source_col.lower())
            if col_idx is not None and col_idx < len(cells):
                raw[target] = cells[col_idx].strip()
        try:
            normalized_rows.append((row_num, _normalize_case_record(raw, defaults=effective_defaults, profile=active_profile)))
        except ValueError as exc:
            rejections.append({"row_number": row_num, "error_code": str(exc)})

    if dry_run:
        existing_ids = set(
            Case.objects.filter(external_id__in=[r["external_id"] for _, r in normalized_rows])
            .values_list("external_id", flat=True)
        )
        return {
            "dry_run": True,
            "format": "xlsx" if is_xlsx else "csv",
            "total_rows": len(rows),
            "valid_count": len(normalized_rows),
            "would_create": sum(1 for _, r in normalized_rows if r["external_id"] not in existing_ids),
            "would_update": sum(1 for _, r in normalized_rows if r["external_id"] in existing_ids),
            "rejected_count": len(rejections),
            "rejections": rejections[:50],
            "sample": [
                {
                    "external_id": r["external_id"],
                    "category": r["category"],
                    "priority": r["priority"],
                    "impact": r["impact"],
                    "effort": r["estimated_effort_minutes"],
                    "required_skills": r["required_skills"],
                }
                for _, r in normalized_rows[:10]
            ],
        }

    checksum = hashlib.sha256(content + json.dumps(effective_map, sort_keys=True).encode("utf-8")).hexdigest()
    clean_name = "".join(c for c in PureWindowsPath(source_name).name if c.isprintable())[:200] or "mapped-upload"
    created_count = 0
    updated_count = 0
    unchanged_count = 0

    with transaction.atomic():
        batch, _ = ImportBatch.objects.get_or_create(checksum=checksum, defaults={"source_name": clean_name})
        for _row_num, values in sorted(normalized_rows, key=lambda pair: pair[1]["external_id"]):
            ext_id = values.pop("external_id")
            existing = Case.objects.filter(external_id=ext_id).first()
            if existing is None:
                Case.objects.create(external_id=ext_id, source_batch=batch, **values)
                created_count += 1
            else:
                changed = False
                for field, val in values.items():
                    if getattr(existing, field) != val:
                        setattr(existing, field, val)
                        changed = True
                if changed:
                    existing.save()
                    updated_count += 1
                else:
                    unchanged_count += 1
        batch.valid_count = created_count + updated_count + unchanged_count
        batch.rejected_count = len(rejections)
        batch.save(update_fields=["valid_count", "rejected_count"])
        AuditEvent.objects.create(actor=actor, action="import_mapped_tabular", entity_id=batch.pk)

    return {
        "dry_run": False,
        "format": "xlsx" if is_xlsx else "csv",
        "batch_id": batch.pk,
        "total_rows": len(rows),
        "created_count": created_count,
        "updated_count": updated_count,
        "unchanged_count": unchanged_count,
        "rejected_count": len(rejections),
        "rejections": rejections[:50],
    }


def validate_connector_url(url: str) -> str:
    """Validate connector endpoint URL with SSRF protection (blocks link-local/metadata IPs)."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Connector URL must use http:// or https:// with a valid hostname.")
    host = parsed.hostname.lower()
    is_loopback = host in {"localhost", "127.0.0.1", "::1"}
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        is_loopback = ip.is_loopback
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError("Link-local and metadata IP addresses are blocked for connectors.")
    except ValueError as exc:
        if "blocked" in str(exc):
            raise
    if not is_loopback and parsed.scheme != "https":
        raise ValueError("External connector endpoints require HTTPS.")
    return cleaned


def _build_auth_headers(connector: ConnectorConfig) -> dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "DecisionOps-Connector/1.0"}
    if connector.auth_mode == ConnectorConfig.AuthMode.NONE or not connector.auth_secret_ref:
        return headers
    secret = os.environ.get(connector.auth_secret_ref, "")
    if not secret:
        raise PermissionError(f"Missing environment secret '{connector.auth_secret_ref}' for connector '{connector.name}'.")
    if connector.auth_mode == ConnectorConfig.AuthMode.BEARER_ENV:
        headers["Authorization"] = f"Bearer {secret}"
    elif connector.auth_mode == ConnectorConfig.AuthMode.BASIC_ENV:
        token = base64.b64encode(secret.encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    elif connector.auth_mode == ConnectorConfig.AuthMode.API_KEY_ENV:
        headers["X-API-Key"] = secret
    return headers


def _map_servicenow_record(record: dict, connector: ConnectorConfig) -> dict:
    status_map = {**DEFAULT_SERVICENOW_STATUS_MAP, **{k.lower(): v for k, v in (connector.status_mapping or {}).items()}}
    sla_hours_map = {**DEFAULT_SERVICENOW_SLA_HOURS, **{k.lower(): v for k, v in (connector.sla_mapping or {}).items()}}
    raw_state = str(record.get("incident_state") or record.get("state") or "new").strip().lower()
    mapped_status = status_map.get(raw_state, Case.Status.OPEN)

    prio_raw = str(record.get("priority") or "3 - Moderate").strip().lower()
    priority = (
        Case.Priority.CRITICAL if "1" in prio_raw or "critical" in prio_raw
        else Case.Priority.HIGH if "2" in prio_raw or "high" in prio_raw
        else Case.Priority.LOW if "4" in prio_raw or "low" in prio_raw
        else Case.Priority.MEDIUM
    )
    impact_raw = str(record.get("impact") or "2").strip().lower()
    impact = 90 if ("1" in impact_raw or "high" in impact_raw) else (35 if ("3" in impact_raw or "low" in impact_raw) else 65)
    sla_hours = sla_hours_map.get(prio_raw, sla_hours_map.get(priority, 24))

    skills = _parse_list_field(record.get("assignment_group") or record.get("u_required_skills") or record.get("category"))
    return {
        "external_id": str(record.get("number") or record.get("sys_id") or "").strip(),
        "category": str(record.get("category") or "itsm").strip()[:60] or "itsm",
        "created_at": record.get("opened_at") or record.get("sys_created_on"),
        "due_at": record.get("sla_due") or record.get("due_date") or None,
        "sla_target_minutes": int(sla_hours) * 60,
        "impact": impact,
        "estimated_effort_minutes": record.get("u_estimated_minutes") or record.get("estimated_effort_minutes") or 45,
        "status": mapped_status,
        "work_type": "incident",
        "priority": priority,
        "cost": record.get("u_estimated_cost") or "0.00",
        "required_skills": skills,
        "dependencies": _parse_dep_list(record.get("parent_incident") or record.get("dependencies")),
    }


def _map_jira_record(record: dict, connector: ConnectorConfig) -> dict:
    fields = record.get("fields") if isinstance(record.get("fields"), dict) else record
    status_cat = ""
    if isinstance(fields.get("status"), dict):
        status_cat = str((fields["status"].get("statusCategory") or {}).get("key") or fields["status"].get("name") or "").lower()
    else:
        status_cat = str(fields.get("status") or "").lower()
    mapped_status = Case.Status.CLOSED if status_cat in {"done", "closed", "resolved"} else Case.Status.OPEN

    prio_name = str((fields.get("priority") or {}).get("name") if isinstance(fields.get("priority"), dict) else fields.get("priority") or "medium").lower()
    impact = DEFAULT_JIRA_PRIORITY_IMPACT.get(prio_name, 60)
    priority = (
        Case.Priority.CRITICAL if prio_name in {"blocker", "highest", "critical"}
        else Case.Priority.HIGH if prio_name == "high"
        else Case.Priority.LOW if prio_name in {"low", "lowest"}
        else Case.Priority.MEDIUM
    )
    est_seconds = fields.get("timeoriginalestimate")
    effort = max(5, int(est_seconds) // 60) if isinstance(est_seconds, (int, float)) and est_seconds > 0 else int(fields.get("estimated_effort_minutes") or 45)
    issuetype = fields.get("issuetype")
    work_type = str(issuetype.get("name") if isinstance(issuetype, dict) else issuetype or "task").lower()[:40]
    deps = []
    for link in fields.get("issuelinks") or []:
        if isinstance(link, dict) and isinstance(link.get("inwardIssue"), dict) and link["inwardIssue"].get("key"):
            deps.append(str(link["inwardIssue"]["key"]))
    return {
        "external_id": str(record.get("key") or fields.get("key") or "").strip(),
        "category": str((fields.get("components") or [{}])[0].get("name") if isinstance(fields.get("components"), list) and fields.get("components") else fields.get("category") or work_type)[:60],
        "created_at": fields.get("created"),
        "due_at": fields.get("duedate"),
        "impact": impact,
        "estimated_effort_minutes": effort,
        "status": mapped_status,
        "work_type": work_type,
        "priority": priority,
        "required_skills": _parse_list_field(fields.get("labels")),
        "dependencies": deps,
    }


def _map_generic_record(record: dict, connector: ConnectorConfig) -> dict:
    fmap = connector.field_mapping or {}
    if not fmap:
        return dict(record)
    mapped = {}
    for target, src_key in fmap.items():
        if src_key in record:
            mapped[target] = record[src_key]
    for k, v in record.items():
        mapped.setdefault(k, v)
    return mapped


def _extract_cursor(records: list[dict], previous: str) -> str:
    timestamps = []
    for rec in records:
        for key in ("sys_updated_on", "updated_at", "updated"):
            val = rec.get(key) or (rec.get("fields") or {}).get(key)
            if val:
                timestamps.append(str(val))
                break
    return max(timestamps) if timestamps else previous


def sync_connector_records(
    connector: ConnectorConfig,
    records: list[dict],
    *,
    mode: str | None = None,
    idempotency_key: str = "",
    actor=None,
) -> SyncRun:
    """Idempotently process records from ServiceNow, Jira, REST API, or Webhook with change detection."""
    effective_mode = mode or (
        SyncRun.Mode.SIMULATION if connector.sync_mode == ConnectorConfig.SyncMode.SIMULATION else SyncRun.Mode.IMPORT
    )
    dry_run = effective_mode == SyncRun.Mode.SIMULATION
    key = idempotency_key.strip()[:120] or hashlib.sha256(
        f"{connector.pk}:{effective_mode}:{json.dumps(records, sort_keys=True, default=str)}".encode("utf-8")
    ).hexdigest()

    existing_run = SyncRun.objects.filter(idempotency_key=key).first()
    if existing_run is not None:
        return existing_run

    cursor_before = connector.last_cursor
    cursor_after = _extract_cursor(records, cursor_before)
    sync_run = SyncRun.objects.create(
        connector=connector,
        mode=effective_mode,
        status=SyncRun.Status.RUNNING,
        idempotency_key=key,
        fetched_count=len(records),
        cursor_before=cursor_before,
        cursor_after=cursor_after,
    )

    created = updated = unchanged = rejected = 0
    change_log: list[dict] = []
    errors: list[str] = []

    mapper = (
        _map_servicenow_record if connector.connector_type == ConnectorConfig.ConnectorType.SERVICENOW
        else _map_jira_record if connector.connector_type == ConnectorConfig.ConnectorType.JIRA
        else _map_generic_record
    )

    try:
        with transaction.atomic():
            batch = None
            if not dry_run:
                batch_hash = hashlib.sha256(f"connector:{connector.pk}:{key}".encode("utf-8")).hexdigest()
                batch, _ = ImportBatch.objects.get_or_create(
                    checksum=batch_hash,
                    defaults={"source_name": f"connector:{connector.name}"[:200]},
                )

            for idx, rec in enumerate(records[:MAX_SYNC_ROWS], start=1):
                try:
                    raw_mapped = mapper(rec, connector)
                    clean = _normalize_case_record(raw_mapped, profile=connector.profile)
                except ValueError as exc:
                    rejected += 1
                    errors.append(f"row {idx}: {exc}")
                    continue

                ext_id = clean.pop("external_id")
                existing = Case.objects.filter(external_id=ext_id).first()
                if existing is None:
                    created += 1
                    change_log.append({"external_id": ext_id, "action": "would_create" if dry_run else "created"})
                    if not dry_run:
                        Case.objects.create(external_id=ext_id, source_batch=batch, **clean)
                else:
                    diffs = {}
                    for field, new_val in clean.items():
                        old_val = getattr(existing, field)
                        if old_val != new_val:
                            diffs[field] = {"from": str(old_val), "to": str(new_val)}
                            if not dry_run:
                                setattr(existing, field, new_val)
                    if diffs:
                        updated += 1
                        change_log.append({
                            "external_id": ext_id,
                            "action": "would_update" if dry_run else "updated",
                            "changes": diffs,
                        })
                        if not dry_run:
                            existing.save()
                    else:
                        unchanged += 1

            if batch is not None:
                batch.valid_count = created + updated + unchanged
                batch.rejected_count = rejected
                batch.save(update_fields=["valid_count", "rejected_count"])

            sync_run.created_count = created
            sync_run.updated_count = updated
            sync_run.unchanged_count = unchanged
            sync_run.rejected_count = rejected
            sync_run.change_log = change_log[:100]
            sync_run.error_summary = "; ".join(errors[:20])
            sync_run.status = SyncRun.Status.PARTIAL if (rejected and (created + updated + unchanged)) else (
                SyncRun.Status.FAILED if (rejected and not (created + updated + unchanged)) else SyncRun.Status.SUCCESS
            )
            sync_run.finished_at = timezone.now()
            sync_run.save()

            if not dry_run and cursor_after:
                connector.last_cursor = cursor_after
                connector.last_sync_at = timezone.now()
                connector.save(update_fields=["last_cursor", "last_sync_at"])
            AuditEvent.objects.create(actor=actor, action=f"connector_{effective_mode}", entity_id=sync_run.pk)
    except Exception as exc:
        sync_run.status = SyncRun.Status.FAILED
        sync_run.error_summary = str(exc)[:500]
        sync_run.finished_at = timezone.now()
        sync_run.save(update_fields=["status", "error_summary", "finished_at"])
        raise

    return sync_run


RETRYABLE_HTTP_CODES = {429, 502, 503, 504}


def _urlopen_with_retry(
    req: urllib.request.Request,
    *,
    opener=None,
    timeout: int = 15,
    max_retries: int = 3,
    base_delay: float = 0.25,
    sleep_fn=time.sleep,
) -> tuple[bytes, int, int]:
    """Execute HTTP request with bounded exponential backoff on transient 429/5xx/network errors."""
    http_call = opener or urllib.request.urlopen
    attempts = max(1, int(max_retries))
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with http_call(req, timeout=timeout) as resp:
                status_code = getattr(resp, "status", 200)
                return resp.read(), int(status_code), attempt
        except urllib.error.HTTPError as exc:
            last_exc = exc
            code = int(getattr(exc, "code", 0) or 0)
            if code not in RETRYABLE_HTTP_CODES or attempt >= attempts:
                raise
            sleep_fn(base_delay * (2 ** (attempt - 1)))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt >= attempts:
                raise
            sleep_fn(base_delay * (2 ** (attempt - 1)))
    assert last_exc is not None
    raise last_exc


def _build_remote_pull_request(connector: ConnectorConfig) -> urllib.request.Request:
    base_url = validate_connector_url(connector.base_url)
    if not base_url:
        raise ValueError("Connector base_url is required for remote pull.")
    headers = _build_auth_headers(connector)

    query: dict[str, str] = {}
    if connector.connector_type == ConnectorConfig.ConnectorType.SERVICENOW:
        if connector.last_cursor:
            query["sysparm_query"] = f"sys_updated_on>={connector.last_cursor}"
        query["sysparm_limit"] = "250"
    elif connector.connector_type == ConnectorConfig.ConnectorType.JIRA:
        if connector.last_cursor:
            query["jql"] = f'updated >= "{connector.last_cursor}"'
        query["maxResults"] = "100"
    elif connector.last_cursor:
        query["updated_since"] = connector.last_cursor

    url = f"{base_url}?{urlencode(query)}" if query else base_url
    return urllib.request.Request(url, headers=headers, method="GET")


def _extract_records_from_payload(payload) -> list[dict]:
    if isinstance(payload, list):
        return list(payload)
    if isinstance(payload, dict):
        records = payload.get("result") or payload.get("issues") or payload.get("results") or payload.get("items")
        if isinstance(records, list):
            return list(records)
        return []
    raise ValueError("Unexpected JSON response shape from connector.")


def probe_connector_connection(
    connector: ConnectorConfig,
    *,
    http_opener=None,
    max_retries: int = 2,
    sleep_fn=time.sleep,
) -> dict:
    """Verify connector URL, credentials, permissions, and JSON shape without mutating data."""
    try:
        req = _build_remote_pull_request(connector)
        raw, status_code, attempts = _urlopen_with_retry(
            req, opener=http_opener, timeout=10, max_retries=max_retries, sleep_fn=sleep_fn
        )
        payload = json.loads(raw.decode("utf-8"))
        records = _extract_records_from_payload(payload)
        return {
            "ok": True,
            "status_code": status_code,
            "attempts": attempts,
            "sample_count": len(records),
            "error": "",
        }
    except PermissionError as exc:
        return {"ok": False, "status_code": 401, "attempts": 0, "sample_count": 0, "error": str(exc)}
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "status_code": int(getattr(exc, "code", 0) or 0),
            "attempts": max_retries,
            "sample_count": 0,
            "error": f"HTTP {exc.code}: {exc.reason}",
        }
    except Exception as exc:
        return {"ok": False, "status_code": 0, "attempts": max_retries, "sample_count": 0, "error": str(exc)}


def pull_remote_connector(
    connector: ConnectorConfig,
    *,
    mode: str | None = None,
    actor=None,
    http_opener=None,
    max_retries: int = 3,
    sleep_fn=time.sleep,
) -> SyncRun:
    """Pull incremental records from REST API, ServiceNow, or Jira with bounded retries & audit logging."""
    req = _build_remote_pull_request(connector)
    try:
        raw, _status_code, _attempts = _urlopen_with_retry(
            req, opener=http_opener, timeout=20, max_retries=max_retries, sleep_fn=sleep_fn
        )
        payload = json.loads(raw.decode("utf-8"))
        records = _extract_records_from_payload(payload)
    except Exception as exc:
        effective_mode = mode or (
            SyncRun.Mode.SIMULATION if connector.sync_mode == ConnectorConfig.SyncMode.SIMULATION else SyncRun.Mode.IMPORT
        )
        failed_key = hashlib.sha256(
            f"failed:{connector.pk}:{effective_mode}:{timezone.now().isoformat()}:{exc}".encode("utf-8")
        ).hexdigest()
        SyncRun.objects.create(
            connector=connector,
            mode=effective_mode,
            status=SyncRun.Status.FAILED,
            idempotency_key=failed_key,
            finished_at=timezone.now(),
            error_summary=str(exc)[:500],
        )
        raise

    return sync_connector_records(connector, records, mode=mode, actor=actor)


def verify_webhook_signature(connector: ConnectorConfig, raw_body: bytes, provided_signature: str) -> bool:
    """Verify HMAC-SHA256 webhook signature using constant-time comparison."""
    if connector.auth_mode != ConnectorConfig.AuthMode.HMAC_WEBHOOK:
        return True
    secret = os.environ.get(connector.auth_secret_ref or "", "")
    if not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    cleaned = (provided_signature or "").strip().removeprefix("sha256=")
    return bool(cleaned) and hmac.compare_digest(expected, cleaned)


def push_external_assignment(
    connector: ConnectorConfig,
    *,
    external_id: str,
    assignment_payload: dict,
    confirmed: bool = False,
    actor=None,
    http_opener=None,
) -> SyncRun:
    """Outbound external write-back — strictly blocked unless explicit permissions + sandbox verification pass."""
    if (
        connector.sync_mode != ConnectorConfig.SyncMode.WRITE_ENABLED
        or not connector.write_permitted
        or not connector.sandbox_verified
        or not confirmed
    ):
        raise PermissionError(
            "External write-back is disabled. Requires sync_mode='write_enabled', "
            "write_permitted=True, sandbox_verified=True, and explicit confirmation."
        )
    base_url = validate_connector_url(connector.base_url)
    headers = {**_build_auth_headers(connector), "Content-Type": "application/json"}
    body = json.dumps({"external_id": external_id, **assignment_payload}).encode("utf-8")
    idem = hashlib.sha256(f"write:{connector.pk}:{external_id}:{body.decode()}".encode("utf-8")).hexdigest()
    existing = SyncRun.objects.filter(idempotency_key=idem).first()
    if existing is not None:
        return existing

    req = urllib.request.Request(base_url, data=body, headers=headers, method="POST")
    opener = http_opener or urllib.request.urlopen
    with opener(req, timeout=20) as resp:
        status_code = getattr(resp, "status", 200)
    run = SyncRun.objects.create(
        connector=connector,
        mode=SyncRun.Mode.WRITE_BACK,
        status=SyncRun.Status.SUCCESS if 200 <= status_code < 300 else SyncRun.Status.FAILED,
        idempotency_key=idem,
        fetched_count=1,
        updated_count=1 if 200 <= status_code < 300 else 0,
        finished_at=timezone.now(),
        change_log=[{"external_id": external_id, "action": "write_back", "http_status": status_code}],
    )
    AuditEvent.objects.create(actor=actor, action="connector_write_back", entity_id=run.pk)
    return run
