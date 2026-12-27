"""End-to-end and unit tests for DecisionOps Operational Planning & Decision Intelligence."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import io
import json
from pathlib import Path
from unittest.mock import patch
import zipfile

import pytest
from django.core.management import call_command
from django.urls import reverse

import decisionops_server
from operations import cluster
from operations.calibration import (
    CalibrationObservation,
    chronological_backtest,
    wilson_ci_95,
)
from operations.connectors import (
    import_mapped_tabular,
    push_external_assignment,
    read_xlsx_rows,
    sync_connector_records,
    validate_connector_url,
)
from operations.cpsat_adapter import cpsat_availability
from operations.ingestion import import_csv
from operations.models import (
    Case,
    ColumnMappingPreset,
    ConnectorConfig,
    Resource,
    SyncRun,
    Team,
    WorkItem,
    WorkItemLog,
    WorkQueue,
)
from operations.profiles import ensure_default_profiles, validate_custom_fields
from operations.resource_planner import (
    ResourceSpec,
    SoftWeights,
    TaskSpec,
    compare_resource_solvers,
    plan_with_resources,
)
from operations.scenario_lab import ScenarioConfig, distribution_stress_test, run_scenario_comparison
from operations.work_queue import (
    add_work_item_log,
    approve_work_queue,
    queue_execution_analytics,
    reassign_work_item,
    update_item,
)

REF = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)


def _build_minimal_xlsx(rows: list[list[str]]) -> bytes:
    """Build a valid minimal .xlsx archive in pure Python for connector tests."""
    buf = io.BytesIO()
    row_xml = []
    for r_idx, row in enumerate(rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            col_letter = chr(ord("A") + c_idx)
            escaped = (
                str(val)
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            cells.append(f'<c r="{col_letter}{r_idx}" t="inlineStr"><is><t>{escaped}</t></is></c>')
        row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 0. Windows PostgreSQL Cold-Start Recovery
# ---------------------------------------------------------------------------


def test_cluster_uses_process_group_not_detached_and_detects_stale_pid(tmp_path):
    source = Path(cluster.__file__).read_text(encoding="utf-8")
    body = source.split("def ensure_local_pg187_running", 1)[1].split("def test_connection", 1)[0]
    assert "CREATE_NEW_PROCESS_GROUP" in body
    assert 'getattr(subprocess, "DETACHED_PROCESS"' not in body
    assert "_pg_isready_state" in body

    # Simulate local pg187 folder with stale postmaster.pid when unreachable.
    pg_root = tmp_path / "pg187"
    (pg_root / "pgsql" / "bin").mkdir(parents=True)
    (pg_root / "data").mkdir(parents=True)
    (pg_root / "pgsql" / "bin" / ("pg_ctl.exe" if __import__("os").name == "nt" else "pg_ctl")).write_bytes(b"")
    (pg_root / "data" / "PG_VERSION").write_text("18\n", encoding="utf-8")
    (pg_root / "data" / "postmaster.pid").write_text("999999\n", encoding="utf-8")

    with patch.object(cluster, "_pg_isready_state", return_value="unreachable"):
        st = cluster.local_pg187_status("127.0.0.1", 5433, tmp_path)
    assert st["installed"] is True
    assert st["state"] == "stopped"
    assert st["stale_pid_detected"] is True

    # Verify ensure_local_pg187_running calls pg_ctl start and waits for ready state.
    states = iter(["unreachable", "ready"])
    with (
        patch.object(cluster, "_pg_isready_state", side_effect=lambda *a: next(states)),
        patch.object(cluster.subprocess, "run") as mock_run,
    ):
        mock_run.return_value.returncode = 0
        assert cluster.ensure_local_pg187_running("127.0.0.1", 5433, tmp_path) is True
        assert mock_run.called


def test_control_middleware_runs_deferred_migrations_once():
    calls = []

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]

    def fake_migrate():
        calls.append("migrate")
        return True

    mw = decisionops_server._ControlMiddleware(app, "tok", lambda: None, on_deferred_migrate=fake_migrate)
    # /healthz/ must never block on deferred migrations
    mw({"PATH_INFO": "/healthz/", "REQUEST_METHOD": "GET", "REMOTE_ADDR": "127.0.0.1"}, lambda *a: None)
    assert calls == []
    for _ in range(2):
        mw({"PATH_INFO": "/", "REQUEST_METHOD": "GET", "REMOTE_ADDR": "127.0.0.1"}, lambda *a: None)
    assert calls == ["migrate"]


# ---------------------------------------------------------------------------
# 1. Generalized Models & Configurable Planning Profiles
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_configurable_planning_profiles_and_recovery_manifest_decimal():
    profiles = ensure_default_profiles()
    assert len(profiles) == 3
    itsm = next(p for p in profiles if p.slug == "itsm-operations")

    cleaned = validate_custom_fields(itsm, {"service_tier": "tier2", "ci_name": "db-01", "irrelevant_col": "drop"})
    assert cleaned == {"service_tier": "tier2", "ci_name": "db-01"}

    with pytest.raises(ValueError, match="must be one of"):
        validate_custom_fields(itsm, {"service_tier": "invalid-tier"})

    team = Team.objects.create(code="ops", name="Ops")
    Resource.objects.create(code="R1", name="Alice", team=team, hourly_cost=Decimal("65.50"), skills=["payments"])
    out = io.StringIO()
    call_command("recovery_manifest", stdout=out)
    manifest = json.loads(out.getvalue())
    assert manifest["tables"]["operations.resource"]["rows"] == 1


# ---------------------------------------------------------------------------
# 2 & 3. Resource-Constrained Planning, Conflicts & Solver Comparison
# ---------------------------------------------------------------------------


def _sample_tasks_and_resources():
    resources = [
        ResourceSpec(
            code="R-PAY", name="Alice", team_code="payments", shift_name="day",
            shift_start_minute=0, shift_end_minute=300, daily_capacity_minutes=240, max_load_pct=100,
            skills=("payments", "tier2"), hourly_cost=60.0, unavailable_windows=((120, 150),),
        ),
        ResourceSpec(
            code="R-SEC", name="Bruno", team_code="security", shift_name="day",
            shift_start_minute=0, shift_end_minute=300, daily_capacity_minutes=240, max_load_pct=100,
            skills=("security", "payments"), hourly_cost=75.0,
        ),
    ]
    tasks = [
        TaskSpec("T-1", "payments", REF - timedelta(hours=3), REF + timedelta(minutes=120), 90, 60, required_skills=("payments",)),
        TaskSpec("T-2", "payments", REF - timedelta(hours=2), REF + timedelta(minutes=240), 80, 60, required_skills=("tier2",), dependencies=("T-1",)),
        TaskSpec("T-3", "security", REF - timedelta(hours=1), REF + timedelta(minutes=150), 95, 90, required_skills=("security",)),
        TaskSpec("T-4", "payments", REF - timedelta(hours=4), REF + timedelta(minutes=280), 65, 90, required_skills=("payments",)),
    ]
    return tasks, resources


def test_resource_planner_enforces_hard_constraints_and_diagnoses_conflicts():
    tasks, resources = _sample_tasks_and_resources()
    # Add an impossible skill task, a dependency cycle pair, and a strict-SLA impossible task.
    tasks.extend([
        TaskSpec("T-NOSKILL", "infra", REF - timedelta(hours=1), REF + timedelta(hours=6), 85, 30, required_skills=("cobol",)),
        TaskSpec("T-CYC-A", "payments", REF - timedelta(hours=1), REF + timedelta(hours=6), 70, 30, required_skills=("payments",), dependencies=("T-CYC-B",)),
        TaskSpec("T-CYC-B", "payments", REF - timedelta(hours=1), REF + timedelta(hours=6), 70, 30, required_skills=("payments",), dependencies=("T-CYC-A",)),
        TaskSpec("T-EXPIRED", "payments", REF - timedelta(hours=5), REF + timedelta(minutes=15), 88, 60, required_skills=("payments",)),
    ])

    plan = plan_with_resources(tasks, resources, as_of=REF, solver="sla_aware", strict_sla=True)
    assert plan.hard_violations == 0
    assert plan.feasible_all is False

    # Verify dependency ordering: T-2 must start at or after T-1 finishes.
    assign_map = {a.task.external_id: a for a in plan.assignments}
    assert "T-1" in assign_map and "T-2" in assign_map
    assert assign_map["T-2"].start_minute >= assign_map["T-1"].end_minute
    # Verify blackout window [120, 150) on R-PAY is never overlapped.
    for a in plan.assignments:
        if a.resource_code == "R-PAY":
            assert a.end_minute <= 120 or a.start_minute >= 150

    conflict_codes = {c.external_id: c.code for c in plan.conflicts}
    assert conflict_codes["T-NOSKILL"] == "no_matching_skills"
    assert conflict_codes["T-CYC-A"] == "cycle_dependency"
    assert conflict_codes["T-CYC-B"] == "cycle_dependency"
    assert conflict_codes["T-EXPIRED"] == "deadline_infeasible"
    assert len(plan.recommendations) >= 1


def test_solver_comparison_exact_and_reproducible():
    tasks, resources = _sample_tasks_and_resources()
    comp = compare_resource_solvers(
        tasks, resources, as_of=REF, solvers=("fifo", "weighted", "sla_aware", "exact_bnb", "heuristic_ls")
    )
    assert len(comp["rows"]) == 5
    for row in comp["rows"]:
        assert row["hard_violations"] == 0
        assert row["scheduled"] == 4

    # Exact reproducibility check
    run1 = plan_with_resources(tasks, resources, as_of=REF, solver="exact_bnb", soft_weights=SoftWeights())
    run2 = plan_with_resources(tasks, resources, as_of=REF, solver="exact_bnb", soft_weights=SoftWeights())
    assert [(a.task.external_id, a.resource_code, a.start_minute) for a in run1.assignments] == [
        (a.task.external_id, a.resource_code, a.start_minute) for a in run2.assignments
    ]
    assert "available" in cpsat_availability()


# ---------------------------------------------------------------------------
# 4. Scenario Laboratory & Distribution Stress Testing
# ---------------------------------------------------------------------------


def test_scenario_lab_comparison_stability_and_distributions():
    tasks, resources = _sample_tasks_and_resources()
    cfg = ScenarioConfig(
        name="Staff Absence + Burst",
        solver="heuristic_ls",
        disabled_resources=("R-SEC",),
        duration_multiplier=1.2,
        inject_burst_count=2,
        inject_burst_effort=45,
        inject_burst_impact=92,
    )
    res = run_scenario_comparison(tasks, resources, as_of=REF, scenario=cfg, distribution="gamma", arrival_rate_per_hour=1.5)
    assert res["baseline"].metrics["scheduled"] == 4
    assert res["scenario"].metrics["unassigned"] >= 1
    assert 0.0 <= res["diff"]["plan_stability_pct"] <= 100.0
    assert len(res["duration_sweep"]) == 4
    assert "not guaranteed" in res["stress_test"]["warning"].lower()

    for dist in ("lognormal", "gamma", "triangular", "uniform"):
        st = distribution_stress_test(res["baseline"], as_of=REF, distribution=dist, trials=60, seed=7)
        assert st["p50_minutes"] <= st["p90_minutes"] <= st["p95_minutes"]


# ---------------------------------------------------------------------------
# 5. Uncertainty Calibration & Chronological Backtesting
# ---------------------------------------------------------------------------


def test_chronological_backtest_and_wilson_ci():
    lo, hi = wilson_ci_95(90, 100)
    assert 80.0 < lo < 90.0 < hi < 96.0

    obs = []
    for i in range(40):
        planned = 40.0 + (i % 4) * 15.0
        # Slight upward bias (1.15x) with bounded variance
        actual = planned * (0.95 + (i % 5) * 0.10)
        obs.append(
            CalibrationObservation(
                external_id=f"CAL-{i:03d}",
                group="payments" if i % 2 == 0 else "security",
                planned_minutes=planned,
                actual_minutes=actual,
                completed_at=REF + timedelta(hours=i + 1),
                sla_minutes=planned * 1.35,
                on_time=actual <= planned * 1.35,
            )
        )
    report = chronological_backtest(obs, data_source="real_operations", min_warmup=8)
    assert report["sufficient_data"] is True
    assert report["data_source"] == "real_operations"
    assert report["evaluated_observations"] == 32
    assert len(report["models"]) == 5
    assert len(report["groups"]) == 2
    assert len(report["error_trend"]) >= 4
    # Calibrated probabilistic models must beat naive 1.0x simple_planned on P90 pinball loss.
    by_model = {m["model"]: m for m in report["models"]}
    assert by_model["lognormal"]["pinball_p90"] < by_model["simple_planned"]["pinball_p90"]


# ---------------------------------------------------------------------------
# 6. Operational Connectors (CSV/Excel, ServiceNow, Jira, Webhooks, Write Guard)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_excel_mapped_import_and_connectors_governance(client, django_user_model, monkeypatch):
    user = django_user_model.objects.create_user(username="integrator", password="StrongPassword123!")
    xlsx_bytes = _build_minimal_xlsx([
        ["TicketID", "Area", "Opened", "ImpactScore", "EffortMin", "Skills"],
        ["XLS-001", "payments", "2026-06-01T08:00:00Z", "90", "45", "payments;tier2"],
        ["XLS-002", "security", "2026-06-01T08:10:00Z", "85", "60", "security"],
    ])
    header, rows = read_xlsx_rows(xlsx_bytes)
    assert header[0] == "TicketID" and len(rows) == 2

    preset = ColumnMappingPreset.objects.create(
        name="Finance Excel",
        file_format=ColumnMappingPreset.FileFormat.XLSX,
        column_map={
            "external_id": "TicketID",
            "category": "Area",
            "created_at": "Opened",
            "impact": "ImpactScore",
            "estimated_effort_minutes": "EffortMin",
            "required_skills": "Skills",
        },
    )
    dry = import_mapped_tabular(xlsx_bytes, "backlog.xlsx", preset=preset, actor=user, dry_run=True)
    assert dry["dry_run"] is True and dry["would_create"] == 2
    assert Case.objects.filter(external_id="XLS-001").exists() is False

    live = import_mapped_tabular(xlsx_bytes, "backlog.xlsx", preset=preset, actor=user, dry_run=False)
    assert live["created_count"] == 2
    assert Case.objects.get(external_id="XLS-001").required_skills == ["payments", "tier2"]

    # ServiceNow simulation + live incremental sync with idempotency & change detection
    snow = ConnectorConfig.objects.create(
        name="ServiceNow Prod",
        connector_type=ConnectorConfig.ConnectorType.SERVICENOW,
        base_url="https://instance.service-now.com/api/now/table/incident",
        sync_mode=ConnectorConfig.SyncMode.SIMULATION,
    )
    snow_records = [
        {
            "number": "INC9001",
            "category": "payments",
            "opened_at": "2026-06-01T08:00:00Z",
            "priority": "2 - High",
            "impact": "1 - High",
            "incident_state": "In Progress",
            "sys_updated_on": "2026-06-01 09:00:00",
        }
    ]
    sim_run = sync_connector_records(snow, snow_records, idempotency_key="snow-sim-1", actor=user)
    assert sim_run.mode == SyncRun.Mode.SIMULATION and sim_run.created_count == 1
    assert Case.objects.filter(external_id="INC9001").exists() is False

    imp_run = sync_connector_records(snow, snow_records, mode=SyncRun.Mode.IMPORT, idempotency_key="snow-imp-1", actor=user)
    assert imp_run.created_count == 1
    snow.refresh_from_db()
    assert snow.last_cursor == "2026-06-01 09:00:00"
    # Replay same idempotency key returns identical SyncRun without duplicating work
    replay = sync_connector_records(snow, snow_records, mode=SyncRun.Mode.IMPORT, idempotency_key="snow-imp-1", actor=user)
    assert replay.pk == imp_run.pk

    # Outbound write-back MUST be blocked by default
    with pytest.raises(PermissionError, match="External write-back is disabled"):
        push_external_assignment(snow, external_id="INC9001", assignment_payload={"assignee": "R1"}, confirmed=True)

    # SSRF & HTTPS guards
    with pytest.raises(ValueError, match="blocked"):
        validate_connector_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValueError, match="HTTPS"):
        validate_connector_url("http://external.example.com/api")

    # HMAC Webhook endpoint verification
    monkeypatch.setenv("TEST_WH_SECRET", "super-secret-hmac-key")
    wh = ConnectorConfig.objects.create(
        name="Inbound Jira Webhook",
        connector_type=ConnectorConfig.ConnectorType.JIRA,
        auth_mode=ConnectorConfig.AuthMode.HMAC_WEBHOOK,
        auth_secret_ref="TEST_WH_SECRET",
        sync_mode=ConnectorConfig.SyncMode.READ_ONLY,
    )
    wh_body = json.dumps({
        "key": "OPS-555",
        "fields": {
            "issuetype": {"name": "Incident"},
            "priority": {"name": "High"},
            "created": "2026-06-01T08:00:00Z",
            "timeoriginalestimate": 1800,
            "labels": ["payments"],
            "status": {"statusCategory": {"key": "indeterminate"}},
        },
    }).encode("utf-8")
    bad_resp = client.post(
        reverse("api-connector-webhook", args=[wh.pk]),
        data=wh_body,
        content_type="application/json",
        HTTP_X_DECISIONOPS_SIGNATURE="sha256=bad",
    )
    assert bad_resp.status_code == 401

    good_sig = hmac.new(b"super-secret-hmac-key", wh_body, hashlib.sha256).hexdigest()
    ok_resp = client.post(
        reverse("api-connector-webhook", args=[wh.pk]),
        data=wh_body,
        content_type="application/json",
        HTTP_X_DECISIONOPS_SIGNATURE=f"sha256={good_sig}",
        HTTP_X_IDEMPOTENCY_KEY="wh-ops-555",
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["created"] == 1
    assert Case.objects.filter(external_id="OPS-555").exists()


# ---------------------------------------------------------------------------
# 7 & 8. Complete E2E Flow: Import -> Resources -> Plan -> Approve -> Execute -> UI
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_end_to_end_decision_center_queue_execution_and_whatif(client, django_user_model):
    op1 = django_user_model.objects.create_user(username="coord", password="StrongPassword123!")
    op2 = django_user_model.objects.create_user(username="agent2", password="StrongPassword123!")
    client.force_login(op1)

    # 1. Import backlog
    csv_data = (
        "external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
        "E2E-001,payments,2026-06-01T07:00:00Z,2026-06-01T11:00:00Z,95,45,open\n"
        "E2E-002,security,2026-06-01T07:10:00Z,2026-06-01T10:30:00Z,90,40,open\n"
        "E2E-003,billing,2026-06-01T07:20:00Z,2026-06-01T14:00:00Z,75,30,open\n"
    ).encode("utf-8")
    import_csv(csv_data, "e2e.csv", actor=op1)

    # 2. Seed sample resources via Decision Center UI
    resp_seed = client.post(reverse("decision-center"), {"action": "seed_resources"})
    assert resp_seed.status_code == 302
    assert Resource.objects.count() >= 4

    # 3. Inspect all Decision Center workspaces & JSON APIs
    for url_name in ("decision-center", "dc-resources", "dc-scenario-lab", "dc-calibration", "dc-connectors"):
        r = client.get(reverse(url_name))
        assert r.status_code == 200, f"Failed GET {url_name}"

    api_res = client.get(reverse("api-resources"))
    assert api_res.status_code == 200 and api_res.json()["count"] >= 4

    api_plan = client.post(
        reverse("api-resource-plan"),
        data=json.dumps({"solver": "heuristic_ls"}),
        content_type="application/json",
    )
    assert api_plan.status_code == 200 and api_plan.json()["metrics"]["scheduled"] == 3

    api_scen = client.post(
        reverse("api-scenario-lab"),
        data=json.dumps({"solver": "sla_aware", "duration_multiplier": 1.25, "inject_burst_count": 2}),
        content_type="application/json",
    )
    assert api_scen.status_code == 200 and "deltas" in api_scen.json()

    api_cal = client.get(reverse("api-calibration"))
    assert api_cal.status_code == 200 and api_cal.json()["data_source"] == "real_operations"

    # 4. Approve & publish resource plan from Decision Center into WorkQueue
    pub_resp = client.post(
        reverse("decision-center"),
        {"action": "publish_resource_plan", "solver": "sla_aware", "approval_notes": "Approved shift plan"},
    )
    assert pub_resp.status_code == 302
    queue = WorkQueue.objects.order_by("-pk").first()
    assert queue is not None and queue.approval_status == WorkQueue.ApprovalStatus.APPROVED
    assert queue.items.count() == 3

    # 5. Execute queue: claim -> reassign -> log comment & incident -> complete with breach_reason
    item = queue.items.select_related("case").order_by("pk").first()
    update_item(item, op1, "claim")
    target_res = Resource.objects.order_by("code").last()
    reassign_work_item(item, op1, target_user=op2, target_resource=target_res, reason="Load rebalance")
    add_work_item_log(item, op2, entry_type=WorkItemLog.EntryType.INCIDENT, severity=WorkItemLog.Severity.WARNING, message="Upstream gateway timeout")
    update_item(item, op2, "complete", actual_minutes=55, breach_reason=WorkItem.BreachReason.EXTERNAL)

    analytics = queue_execution_analytics(queue)
    assert analytics["completed_items"] == 1
    assert analytics["reassignments"] == 1
    assert analytics["incident_count"] == 1
    assert analytics["breach_reasons"].get("external_blocker") == 1

    # Approve queue helper & view still works cleanly
    approve_work_queue(queue, op1, notes="Confirmed")
    q_page = client.get(reverse("work-queue", args=[queue.pk]))
    assert q_page.status_code == 200
    assert b"Upstream gateway timeout" in q_page.content

    # 6. Integrated What-If slider applies capacity directly into a new saved simulation
    apply_resp = client.post(
        reverse("apply-what-if", args=[queue.comparison_id]),
        {"capacity": "360", "objective": "maximum-impact"},
    )
    assert apply_resp.status_code == 302
    assert "/day-plan/" in apply_resp.url

    # 7. Queue HTTP endpoints: approve, reassign, and log
    assert client.post(reverse("approve-queue", args=[queue.pk]), {"approval_notes": "Checked"}).status_code == 302
    item2 = queue.items.filter(status=WorkItem.Status.QUEUED).first()
    assert item2 is not None
    assert client.post(
        reverse("work-item-reassign", args=[item2.pk]),
        {"target_user_id": op2.pk, "target_resource_id": target_res.pk, "reason": "Shift handoff"},
    ).status_code == 302
    assert client.post(
        reverse("work-item-log", args=[item2.pk]),
        {"entry_type": "comment", "severity": "info", "message": "Handoff verified"},
    ).status_code == 302

    # 8. Resources, Scenario Lab & Connectors UI POST flows + API create resource
    assert client.post(
        reverse("dc-resources"),
        {"action": "create_team", "code": "qa-team", "name": "QA Team", "description": "Checks", "max_parallel_cases": 5},
    ).status_code == 302
    qa_team = Team.objects.get(code="qa-team")
    assert client.post(
        reverse("dc-resources"),
        {
            "action": "create_resource",
            "code": "OP-QA1",
            "name": "QA One",
            "team": qa_team.pk,
            "shift_name": "day",
            "shift_start_minute": 0,
            "shift_end_minute": 480,
            "daily_capacity_minutes": 480,
            "max_load_pct": 90,
            "skills": "payments, qa",
            "hourly_cost": "55.00",
        },
    ).status_code == 302
    qa_res = Resource.objects.get(code="OP-QA1")
    assert client.post(
        reverse("dc-resources"),
        {"action": "toggle_resource", "resource_id": qa_res.pk},
    ).status_code == 302

    assert client.post(
        reverse("api-resources"),
        data=json.dumps({
            "code": "OP-API1",
            "name": "API Agent",
            "shift_name": "day",
            "shift_start_minute": 0,
            "shift_end_minute": 480,
            "daily_capacity_minutes": 400,
            "max_load_pct": 95,
            "skills": "billing",
            "hourly_cost": "60.00",
        }),
        content_type="application/json",
    ).status_code == 201

    scen_post = client.post(
        reverse("dc-scenario-lab"),
        {
            "name": "Stress Peak",
            "solver": "heuristic_ls",
            "capacity_scale": "0.9",
            "shift_delta_minutes": "0",
            "duration_multiplier": "1.15",
            "deadline_shift_minutes": "-30",
            "cost_multiplier": "1.1",
            "inject_burst_count": "1",
            "inject_burst_effort": "30",
            "inject_burst_impact": "80",
            "priority_boost_category": "payments",
            "distribution": "gamma",
            "arrival_rate_per_hour": "1.0",
            "enforce_skills": "on",
        },
    )
    assert scen_post.status_code == 200
    assert b"Baseline vs Scenario" in scen_post.content

    for ctype, cname in (("servicenow", "SNOW UI"), ("jira", "Jira UI"), ("rest_api", "REST UI")):
        assert client.post(
            reverse("dc-connectors"),
            {
                "action": "create_connector",
                "name": cname,
                "connector_type": ctype,
                "base_url": "https://sandbox.example.com/api",
                "auth_mode": "none",
                "sync_mode": "simulation",
            },
        ).status_code == 302
        conn = ConnectorConfig.objects.get(name=cname)
        assert client.post(
            reverse("dc-connectors"),
            {"action": "simulate_sample_sync", "connector_id": conn.pk},
        ).status_code == 302


@pytest.mark.django_db
def test_remote_connector_pull_write_back_and_cli_commands(tmp_path, django_user_model, monkeypatch):
    from operations.calibration import audit_uci_servicenow_dataset
    from operations.connectors import pull_remote_connector
    from operations.profiles import profile_enabled_fields

    user = django_user_model.objects.create_user(username="cliop", password="StrongPassword123!")
    profiles = ensure_default_profiles()
    bo = next(p for p in profiles if p.slug == "backoffice-claims")
    assert "cost" in profile_enabled_fields(bo)
    assert validate_custom_fields(bo, {"regulatory_flag": True}) == {"regulatory_flag": True}
    with pytest.raises(ValueError, match="boolean"):
        validate_custom_fields(bo, {"regulatory_flag": "yes"})

    # Test CSV mapped import (dry_run + live + update detection)
    csv_raw = b"id,cat,created,impact,mins,skills\nMAP-1,payments,2026-06-01 08:00:00,80,30,payments\n"
    res_csv = import_mapped_tabular(
        csv_raw,
        "mapped.csv",
        column_map={"external_id": "id", "category": "cat", "created_at": "created", "estimated_effort_minutes": "mins", "required_skills": "skills"},
        actor=user,
        dry_run=False,
    )
    assert res_csv["created_count"] == 1
    res_csv_again = import_mapped_tabular(
        csv_raw,
        "mapped.csv",
        column_map={"external_id": "id", "category": "cat", "created_at": "created", "estimated_effort_minutes": "mins", "required_skills": "skills"},
        actor=user,
        dry_run=False,
    )
    assert res_csv_again["unchanged_count"] == 1

    # Test remote pull & triple-guarded write-back with mocked HTTP opener
    monkeypatch.setenv("SNOW_SANDBOX_TOKEN", "test-token-value")
    snow = ConnectorConfig.objects.create(
        name="SNOW Sandbox",
        connector_type=ConnectorConfig.ConnectorType.SERVICENOW,
        base_url="https://sandbox.service-now.com/api/now/table/incident",
        auth_mode=ConnectorConfig.AuthMode.BEARER_ENV,
        auth_secret_ref="SNOW_SANDBOX_TOKEN",
        sync_mode=ConnectorConfig.SyncMode.READ_ONLY,
    )

    class _FakeResp:
        status = 200
        def __init__(self, body: bytes):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    pull_payload = json.dumps({
        "result": [{
            "number": "INC-PULL-1",
            "category": "payments",
            "opened_at": "2026-06-01 08:00:00",
            "priority": "2 - High",
            "impact": "1 - High",
            "incident_state": "New",
            "sys_updated_on": "2026-06-01 08:30:00",
        }]
    }).encode("utf-8")
    pull_run = pull_remote_connector(snow, actor=user, http_opener=lambda req, timeout=20: _FakeResp(pull_payload))
    assert pull_run.created_count == 1

    # Enable all write-back guards and test sandbox-verified push
    snow.sync_mode = ConnectorConfig.SyncMode.WRITE_ENABLED
    snow.write_permitted = True
    snow.sandbox_verified = True
    snow.save()
    wb_run = push_external_assignment(
        snow,
        external_id="INC-PULL-1",
        assignment_payload={"resource": "OP-ALICE"},
        confirmed=True,
        actor=user,
        http_opener=lambda req, timeout=20: _FakeResp(b'{"ok":true}'),
    )
    assert wb_run.mode == SyncRun.Mode.WRITE_BACK and wb_run.status == SyncRun.Status.SUCCESS

    # Test synthetic UCI dataset audit (hermetic in CI)
    uci_zip = tmp_path / "mini_uci.zip"
    uci_rows = ["number,opened_at,resolved_at,closed_at,sla_due,category,impact,priority"]
    for i in range(45):
        day = 1 + (i // 10)
        hr = 8 + (i % 10)
        uci_rows.append(
            f"INC{i:05d},0{day}/06/2026 {hr:02d}:00,0{day}/06/2026 {hr:02d}:45,,?,Category {i % 3},2 - Medium,3 - Moderate"
        )
    with zipfile.ZipFile(uci_zip, "w") as zf:
        zf.writestr("incident_event_log.csv", "\n".join(uci_rows))
    audit = audit_uci_servicenow_dataset(uci_zip, max_incidents=45)
    assert audit["available"] is True and audit["missing_sla_pct"] == 100.0
    assert audit["backtest"]["sufficient_data"] is True

    # Test management commands: benchmark_solvers & calibrate_uncertainty
    out_bench = io.StringIO()
    call_command("benchmark_solvers", "--seed", "7", "--json", stdout=out_bench)
    bench_data = json.loads(out_bench.getvalue())
    assert len(bench_data["workloads"]) == 3
    assert all(w["reproducible_exact"] for w in bench_data["workloads"])

    out_cal = io.StringIO()
    call_command("calibrate_uncertainty", "--dataset", "--cache", str(uci_zip), "--json", stdout=out_cal)
    cal_data = json.loads(out_cal.getvalue())
    assert cal_data["real_operations"]["data_source"] == "real_operations"
    assert cal_data["dataset_benchmark"]["data_source"] == "dataset_benchmark"
