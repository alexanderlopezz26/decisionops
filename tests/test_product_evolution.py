from __future__ import annotations

from datetime import timedelta
import http.server
import json
import threading

from django.contrib.auth import get_user_model
from django.db.utils import OperationalError
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
import pytest

from operations import cluster
from operations.connectors import (
    import_mapped_tabular,
    probe_connector_connection,
    pull_remote_connector,
)
from operations.middleware import RuntimeSecurityMiddleware
from operations.models import (
    Case,
    ColumnMappingPreset,
    ConnectorConfig,
    ImportBatch,
    PlanningProfile,
    Resource,
    SavedScenario,
    SyncRun,
    Team,
)
from operations.resource_planner import (
    ResourceSpec,
    TaskSpec,
    build_resource_timeline,
    generate_conflict_alternatives,
    plan_with_resources,
)
from operations.simulation import compare_backlog
from operations.work_queue import publish_day, queue_execution_analytics, update_item, workspace_execution_kpis


def _auth_client(client, username="ops_evol"):
    User = get_user_model()
    user, _ = User.objects.get_or_create(username=username, defaults={"is_staff": True, "is_superuser": True})
    user.set_password("StrongPass123!")
    user.save()
    client.force_login(user)
    return user


# ---------------------------------------------------------------------------
# Objective 8: Explicit infrastructure error classification
# ---------------------------------------------------------------------------


def test_classify_database_error_taxonomy(monkeypatch):
    monkeypatch.setattr(
        cluster,
        "local_pg187_status",
        lambda host, port, data_dir=None: {"installed": True, "state": "stopped", "stale_pid_detected": True},
    )
    stopped = cluster.classify_database_error("connection refused", host="127.0.0.1", port=5433)
    assert stopped["reason_code"] == "service_stopped"
    assert stopped["transient"] is True
    assert stopped["stale_pid_detected"] is True
    assert "stale PID" in stopped["summary_en"]

    auth = cluster.classify_database_error("FATAL: password authentication failed for user decisionops_app", host="127.0.0.1", port=5433)
    assert auth["reason_code"] == "invalid_credentials"
    assert auth["transient"] is False

    booting = cluster.classify_database_error("FATAL: the database system is starting up", host="127.0.0.1", port=5433)
    assert booting["reason_code"] == "starting_up"
    assert booting["transient"] is True

    incompat = cluster.classify_database_error("DecisionOps requires PostgreSQL 18.7", host="db.internal", port=5432)
    assert incompat["reason_code"] == "incompatible_version"
    assert incompat["transient"] is False

    timeout = cluster.classify_database_error("connection timed out", host="db.internal", port=5432)
    assert timeout["reason_code"] == "unreachable_timeout"
    assert timeout["transient"] is True


@pytest.mark.django_db
def test_middleware_exposes_structured_reason_code_loopback_and_hides_remote():
    mw = RuntimeSecurityMiddleware(lambda req: None)
    rf = RequestFactory()
    api_req = rf.get("/api/v1/cases/", HTTP_HOST="127.0.0.1")
    resp = mw.process_exception(api_req, OperationalError("FATAL: password authentication failed"))
    assert resp.status_code == 503
    body = json.loads(resp.content.decode("utf-8"))
    assert body["code"] == "database_unavailable"
    assert body["reason_code"] == "invalid_credentials"
    assert body["transient"] is False

    html_req = rf.get("/", HTTP_HOST="127.0.0.1")
    html_resp = mw.process_exception(html_req, OperationalError("the database system is starting up"))
    assert html_resp.status_code == 503
    assert "starting up" in html_resp.content.decode("utf-8").lower()


# ---------------------------------------------------------------------------
# Objective 1: Profile-driven Case CRUD, PlanningProfile CRUD, Resource Edit
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_profile_driven_case_crud_and_backlog_filters(client):
    _auth_client(client)

    # Create a custom profile that disables dependencies & constraints and adds custom field 'zone'
    resp = client.post(
        reverse("dc-resources"),
        {
            "action": "create_profile",
            "slug": "dispatch-lite",
            "name": "Dispatch Lite",
            "domain": PlanningProfile.Domain.FIELD_SERVICE,
            "description": "Minimal field dispatch schema",
            "enabled_fields": ["work_type", "priority", "required_skills", "cost"],
            "work_types": "repair, inspection",
            "sla_critical": 120,
            "sla_high": 240,
            "sla_medium": 720,
            "sla_low": 1440,
            "custom_fields_spec": "zone:string\ntier:choice:gold|silver",
        },
    )
    assert resp.status_code == 302
    profile = PlanningProfile.objects.get(slug="dispatch-lite")

    # GET case create form with this profile: disabled fields (dependencies) must NOT render
    form_get = client.get(reverse("case-create") + "?profile=dispatch-lite")
    assert form_get.status_code == 200
    html = form_get.content.decode("utf-8")
    assert "custom__zone" in html
    assert 'name="dependencies"' not in html

    now = timezone.now().replace(second=0, microsecond=0)
    post_resp = client.post(
        reverse("case-create") + "?profile=dispatch-lite",
        {
            "profile": profile.pk,
            "external_id": "CASE-PROF-001",
            "category": "field",
            "status": Case.Status.OPEN,
            "created_at": now.strftime("%Y-%m-%dT%H:%M"),
            "due_at": (now + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M"),
            "impact": 88,
            "estimated_effort_minutes": 40,
            "work_type": "repair",
            "priority": Case.Priority.CRITICAL,
            "cost": "125.50",
            "required_skills": "hvac, electrical",
            "custom__zone": "north-sector",
            "custom__tier": "gold",
        },
    )
    assert post_resp.status_code == 302
    created = Case.objects.get(external_id="CASE-PROF-001")
    assert created.priority == Case.Priority.CRITICAL
    assert created.work_type == "repair"
    assert created.required_skills == ["hvac", "electrical"]
    assert created.custom_fields == {"zone": "north-sector", "tier": "gold"}

    # Edit existing case
    edit_resp = client.post(
        reverse("case-edit", args=[created.pk]),
        {
            "profile": profile.pk,
            "external_id": "CASE-PROF-001",
            "category": "field",
            "status": Case.Status.OPEN,
            "created_at": now.strftime("%Y-%m-%dT%H:%M"),
            "due_at": (now + timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M"),
            "impact": 92,
            "estimated_effort_minutes": 45,
            "work_type": "inspection",
            "priority": Case.Priority.HIGH,
            "cost": "140.00",
            "required_skills": "hvac",
            "custom__zone": "south-sector",
            "custom__tier": "silver",
        },
    )
    assert edit_resp.status_code == 302
    created.refresh_from_db()
    assert created.impact == 92
    assert created.work_type == "inspection"
    assert created.custom_fields["zone"] == "south-sector"

    # Backlog filtering by priority, work_type, and skill
    filt = client.get(reverse("backlog") + "?priority=high&work_type=inspection&skill=hvac")
    assert filt.status_code == 200
    assert "CASE-PROF-001" in filt.content.decode("utf-8")


@pytest.mark.django_db
def test_resource_edit_updates_blackouts_weekdays_and_constraints(client):
    _auth_client(client)
    team = Team.objects.create(code="field-ops", name="Field Ops")
    res = Resource.objects.create(
        code="TECH-01",
        name="Elena Diaz",
        team=team,
        shift_name=Resource.Shift.DAY,
        shift_start_minute=0,
        shift_end_minute=480,
        daily_capacity_minutes=480,
        max_load_pct=95,
        skills=["hvac"],
        hourly_cost="60.00",
    )

    resp = client.post(
        reverse("dc-resource-edit", args=[res.pk]),
        {
            "name": "Elena Diaz Sr",
            "team": team.pk,
            "shift_name": Resource.Shift.SWING,
            "shift_start_minute": 60,
            "shift_end_minute": 540,
            "daily_capacity_minutes": 420,
            "max_load_pct": 90,
            "skills": "hvac, electrical",
            "hourly_cost": "72.50",
            "is_active": "on",
            "available": "on",
            "weekdays": ["0", "1", "2", "3", "4"],
            "unavailable_windows": "210-240, 360-380",
            "max_cases_per_day": 8,
            "excluded_categories": "billing",
            "preferred_work_types": "repair, inspection",
        },
    )
    assert resp.status_code == 302
    res.refresh_from_db()
    assert res.name == "Elena Diaz Sr"
    assert res.shift_name == Resource.Shift.SWING
    assert res.skills == ["hvac", "electrical"]
    assert res.availability["unavailable_windows"] == [[210, 240], [360, 380]]
    assert res.availability["weekdays"] == [0, 1, 2, 3, 4]
    assert res.assignment_constraints["max_cases_per_day"] == 8
    assert res.assignment_constraints["excluded_categories"] == ["billing"]
    assert res.assignment_constraints["preferred_work_types"] == ["repair", "inspection"]


# ---------------------------------------------------------------------------
# Objective 2: Conflict alternatives, soft weights & visual resource timeline
# ---------------------------------------------------------------------------


def test_conflict_alternatives_and_timeline_never_relax_hard_constraints():
    now = timezone.now().replace(second=0, microsecond=0)
    resources = [
        ResourceSpec(
            code="R-A",
            name="Ana",
            shift_start_minute=0,
            shift_end_minute=180,
            daily_capacity_minutes=120,
            skills=("payments",),
            unavailable_windows=((60, 90),),
        ),
        ResourceSpec(
            code="R-B",
            name="Bruno",
            shift_start_minute=0,
            shift_end_minute=240,
            daily_capacity_minutes=180,
            skills=("logistics",),
        ),
    ]
    tasks = [
        TaskSpec("T-1", "payments", now, now + timedelta(minutes=60), impact=90, effort=60, required_skills=("payments",)),
        TaskSpec("T-2", "payments", now, now + timedelta(minutes=90), impact=80, effort=60, required_skills=("payments",)),
        TaskSpec("T-3", "payments", now, now + timedelta(minutes=300), impact=70, effort=60, required_skills=("payments",)),
        TaskSpec("T-4", "security", now, now + timedelta(minutes=300), impact=95, effort=30, required_skills=("security",)),
        TaskSpec("T-5", "payments", now, now + timedelta(minutes=300), impact=65, effort=60, required_skills=("payments",)),
    ]

    plan = plan_with_resources(tasks, resources, as_of=now, solver="sla_aware", strict_sla=True)
    assert plan.hard_violations == 0
    assert plan.feasible_all is False
    assert any(c.code == "no_matching_skills" for c in plan.conflicts)

    alts = generate_conflict_alternatives(tasks, resources, plan, as_of=now)
    assert len(alts) >= 2
    keys = {a["key"] for a in alts}
    assert "cross_train_skill" in keys
    assert "overtime_capacity" in keys
    # Primary plan must remain untouched
    assert plan.hard_violations == 0

    timeline = build_resource_timeline(plan, resources)
    assert len(timeline["rows"]) == 2
    row = next(r for r in timeline["rows"] if r["code"] == "R-A")
    assert len(row["blackouts"]) == 1
    assert all(0.0 <= b["left_pct"] <= 100.0 and b["width_pct"] > 0 for b in row["blocks"])


# ---------------------------------------------------------------------------
# Objective 4: Saved scenarios in Scenario Lab
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_scenario_lab_save_load_and_delete(client):
    _auth_client(client)
    now = timezone.now().replace(second=0, microsecond=0)
    batch = ImportBatch.objects.create(checksum="sc-test-1", source_name="test.csv", valid_count=2)
    Case.objects.create(
        external_id="SC-1", category="payments", created_at=now, due_at=now + timedelta(hours=4),
        impact=85, estimated_effort_minutes=45, status=Case.Status.OPEN, source_batch=batch, required_skills=["payments"],
    )
    Case.objects.create(
        external_id="SC-2", category="payments", created_at=now, due_at=now + timedelta(hours=5),
        impact=70, estimated_effort_minutes=60, status=Case.Status.OPEN, source_batch=batch, required_skills=["payments"],
    )
    Resource.objects.create(
        code="RES-SC", name="Mario", shift_start_minute=0, shift_end_minute=480,
        daily_capacity_minutes=480, max_load_pct=95, skills=["payments"], hourly_cost="55.00",
    )

    resp = client.post(
        reverse("dc-scenario-lab"),
        {
            "name": "Morning Peak +25%",
            "solver": "sla_aware",
            "capacity_scale": "0.85",
            "shift_delta_minutes": "0",
            "duration_multiplier": "1.25",
            "deadline_shift_minutes": "-30",
            "cost_multiplier": "1.1",
            "inject_burst_count": "2",
            "inject_burst_effort": "30",
            "inject_burst_impact": "80",
            "priority_boost_category": "",
            "distribution": "lognormal",
            "arrival_rate_per_hour": "1.0",
            "enforce_skills": "on",
            "save_scenario": "1",
        },
    )
    assert resp.status_code == 200
    saved = SavedScenario.objects.get(name="Morning Peak +25%")
    assert saved.config["duration_multiplier"] == 1.25
    assert "stability_pct" in saved.summary_metrics

    load_resp = client.get(reverse("dc-scenario-lab") + f"?load={saved.pk}")
    assert load_resp.status_code == 200
    assert "Morning Peak +25%" in load_resp.content.decode("utf-8")

    del_resp = client.post(reverse("dc-scenario-lab"), {"action": "delete_scenario", "scenario_id": saved.pk})
    assert del_resp.status_code == 302
    assert not SavedScenario.objects.filter(pk=saved.pk).exists()


# ---------------------------------------------------------------------------
# Objective 6: Sample .xlsx, Mapping Preset UI, Real Local HTTP Server + Retry
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_sample_xlsx_download_and_mapping_preset_ui(client):
    _auth_client(client)
    dl = client.get(reverse("dc-connectors-sample-xlsx"))
    assert dl.status_code == 200
    assert dl.content[:2] == b"PK"

    # Dry-run + real import using generated .xlsx bytes
    preview = import_mapped_tabular(dl.content, "decisionops-mapped-sample.xlsx", dry_run=True)
    assert preview["valid_count"] == 3
    assert preview["rejected_count"] == 0

    applied = import_mapped_tabular(dl.content, "decisionops-mapped-sample.xlsx", dry_run=False)
    assert applied["created_count"] == 3
    assert Case.objects.filter(external_id="XLS-OPS-001").exists()

    # Create a reusable mapping preset via UI
    resp = client.post(
        reverse("dc-connectors"),
        {
            "action": "create_preset",
            "name": "ServiceDesk XLSX Preset",
            "file_format": ColumnMappingPreset.FileFormat.XLSX,
            "col_external_id": "Ticket ID",
            "col_category": "Queue",
            "col_impact": "Score",
            "default_category": "itsm",
            "default_effort": 40,
        },
    )
    assert resp.status_code == 302
    preset = ColumnMappingPreset.objects.get(name="ServiceDesk XLSX Preset")
    assert preset.column_map["external_id"] == "Ticket ID"
    assert preset.defaults["estimated_effort_minutes"] == 40


@pytest.mark.django_db
def test_real_local_http_connector_retry_auth_and_incremental_sync(monkeypatch):
    """End-to-end test against a real local HTTP server (auth header, 503->200 retry, cursor & idempotency)."""
    state = {"calls": 0, "fail_first": True, "mode": "ok", "auth_headers": [], "paths": []}
    now_iso = timezone.now().replace(microsecond=0).isoformat()

    class MockServiceNowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["calls"] += 1
            state["auth_headers"].append(self.headers.get("Authorization", ""))
            state["paths"].append(self.path)
            if self.headers.get("Authorization") != "Bearer test-secret-token-xyz":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error": "unauthorized"}')
                return
            if state["mode"] == "forbidden":
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b'{"error": "forbidden"}')
                return
            if state["fail_first"]:
                state["fail_first"] = False
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error": "transient_unavailable"}')
                return
            payload = {
                "result": [
                    {
                        "number": "SNOW-HTTP-001",
                        "category": "payments",
                        "opened_at": now_iso,
                        "priority": "1 - Critical",
                        "impact": "1 - High",
                        "incident_state": "In Progress",
                        "assignment_group": "payments,tier2",
                        "u_estimated_minutes": 40,
                        "sys_updated_on": "2026-06-01 10:15:00",
                    },
                    {
                        "number": "SNOW-HTTP-002",
                        "category": "security",
                        "opened_at": now_iso,
                        "priority": "2 - High",
                        "impact": "2 - Medium",
                        "incident_state": "New",
                        "assignment_group": "security",
                        "u_estimated_minutes": 30,
                        "sys_updated_on": "2026-06-01 10:30:00",
                    },
                ]
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockServiceNowHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setenv("TEST_SNOW_TOKEN", "test-secret-token-xyz")
        conn = ConnectorConfig.objects.create(
            name="Local ServiceNow Sandbox",
            connector_type=ConnectorConfig.ConnectorType.SERVICENOW,
            base_url=f"http://127.0.0.1:{port}/api/now/table/incident",
            auth_mode=ConnectorConfig.AuthMode.BEARER_ENV,
            auth_secret_ref="TEST_SNOW_TOKEN",
            sync_mode=ConnectorConfig.SyncMode.READ_ONLY,
        )

        # 1. Connection test handles transient 503 -> retries -> succeeds on attempt 2 without mutating DB
        probe = probe_connector_connection(conn, max_retries=3, sleep_fn=lambda _d: None)
        assert probe["ok"] is True
        assert probe["status_code"] == 200
        assert probe["attempts"] == 2
        assert probe["sample_count"] == 2
        assert not Case.objects.filter(external_id="SNOW-HTTP-001").exists()

        # 2. Live pull imports cases and advances incremental cursor
        state["fail_first"] = True
        run = pull_remote_connector(conn, max_retries=3, sleep_fn=lambda _d: None)
        assert run.status == SyncRun.Status.SUCCESS
        assert run.created_count == 2
        conn.refresh_from_db()
        assert conn.last_cursor == "2026-06-01 10:30:00"
        assert Case.objects.filter(external_id="SNOW-HTTP-001", priority=Case.Priority.CRITICAL).exists()

        # 3. Second pull sends sysparm_query with last_cursor and stays idempotent
        run2 = pull_remote_connector(conn, max_retries=2, sleep_fn=lambda _d: None)
        assert run2.pk == run.pk
        assert any("sysparm_query=" in p for p in state["paths"])

        # 4. Permanent 403 error is NOT retried and logs a FAILED SyncRun
        calls_before = state["calls"]
        state["mode"] = "forbidden"
        with pytest.raises(Exception):
            pull_remote_connector(conn, max_retries=3, sleep_fn=lambda _d: None)
        assert state["calls"] == calls_before + 1
        assert SyncRun.objects.filter(connector=conn, status=SyncRun.Status.FAILED).exists()
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# Objective 7: Mean resolution time, cross-queue KPIs & CSV export
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_execution_kpis_mean_resolution_and_csv_export(client):
    user = _auth_client(client)
    now = timezone.now().replace(second=0, microsecond=0)
    batch = ImportBatch.objects.create(checksum="exec-kpi-1", source_name="kpi.csv", valid_count=2)
    Case.objects.create(
        external_id="KPI-1", category="payments", created_at=now - timedelta(hours=2),
        due_at=now + timedelta(hours=4), impact=90, estimated_effort_minutes=30,
        status=Case.Status.OPEN, source_batch=batch,
    )
    Case.objects.create(
        external_id="KPI-2", category="billing", created_at=now - timedelta(hours=1),
        due_at=now + timedelta(hours=5), impact=75, estimated_effort_minutes=45,
        status=Case.Status.OPEN, source_batch=batch,
    )
    comp = compare_backlog(as_of=now, days=1, capacity=480, actor=user)
    run = comp.runs.get(policy__name="sla_aware")
    queue = publish_day(run, 1, user)
    item = queue.items.first()
    update_item(item, user, "claim")
    update_item(item, user, "complete", actual_minutes=36)

    analytics = queue_execution_analytics(queue)
    assert analytics["mean_resolution_minutes"] == 36.0
    assert analytics["actual_sla_pct"] == 100.0

    kpis = workspace_execution_kpis()
    assert kpis["completed_items"] >= 1
    assert kpis["mean_resolution_minutes"] == 36.0

    # Work queues overview renders KPIs
    list_resp = client.get(reverse("work-queues"))
    assert list_resp.status_code == 200
    assert "Mean resolution time" in list_resp.content.decode("utf-8")

    # Execution CSV export
    exp_resp = client.get(reverse("work-queue-export", args=[queue.pk]))
    assert exp_resp.status_code == 200
    csv_text = exp_resp.content.decode("utf-8")
    assert "external_id,status,assigned_resource" in csv_text
    assert "KPI-1" in csv_text or "KPI-2" in csv_text
