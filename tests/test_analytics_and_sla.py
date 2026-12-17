from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import zipfile

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from operations.analytics import (
    capacity_sensitivity,
    explain_day_plan,
    historical_effort_calibration,
    simulate_plan_risk,
)
from operations.day_planning import day_plans
from operations.decision import SLA_AWARE, CaseInput, case_sla_status, rank
from operations.ingestion import import_csv
from operations.models import SimulationComparison, WorkItem
from operations.simulation import compare_backlog
from operations.work_queue import publish_day, update_item

AS_OF = datetime(2026, 1, 15, 9, tzinfo=timezone.utc)


def _case(key, *, due_min=60, impact=50, effort=30, category="review", age_hours=24):
    return CaseInput(
        key,
        category,
        AS_OF - timedelta(hours=age_hours),
        AS_OF + timedelta(minutes=due_min),
        impact,
        effort,
    )


def test_sla_aware_prioritizes_rescuable_over_already_breached():
    breached = _case("breached", due_min=-120, impact=70, effort=30, age_hours=48)
    rescuable = _case("rescuable", due_min=45, impact=70, effort=30, age_hours=12)
    ranked = rank([breached, rescuable], SLA_AWARE, AS_OF)
    assert [r.case.external_id for r in ranked] == ["rescuable", "breached"]
    assert ranked[0].contributions["sla_rescue"] > 0
    assert ranked[1].contributions["sla_rescue"] == 0.0
    assert case_sla_status(breached, AS_OF)[0] == "breached"
    assert case_sla_status(rescuable, AS_OF)[0] == "at_risk"
    assert case_sla_status(_case("safe", due_min=4000), AS_OF)[0] == "on_track"


def test_explain_day_plan_and_counterfactuals():
    cases = [
        _case("fit-high", due_min=60, impact=90, effort=30),
        _case("displaced", due_min=120, impact=40, effort=45),
        _case("oversized", due_min=180, impact=100, effort=120),
        _case("impossible-sla", due_min=10, impact=80, effort=25),
        _case("zero-val", due_min=120, impact=0, effort=10),
    ]
    plans = day_plans(cases, AS_OF, 60)
    max_impact = plans[2]
    protect = plans[3]

    exp_imp = explain_day_plan(cases, max_impact, AS_OF, 60)
    assert "fit-high" in exp_imp["selected_notes"]
    codes_imp = {row["external_id"]: row["code"] for row in exp_imp["excluded_notes"]}
    assert codes_imp["oversized"] == "exceeds_capacity"
    assert codes_imp["zero-val"] == "zero_impact"
    assert codes_imp["displaced"] == "displaced_by_objective"

    exp_sla = explain_day_plan(cases, protect, AS_OF, 60)
    codes_sla = {row["external_id"]: row["code"] for row in exp_sla["excluded_notes"]}
    assert codes_sla["impossible-sla"] == "deadline_impossible"


def test_capacity_sensitivity_and_monte_carlo_reproducibility():
    cases = [
        _case("a", due_min=90, impact=80, effort=30),
        _case("b", due_min=90, impact=60, effort=30),
        _case("c", due_min=120, impact=50, effort=30),
    ]
    sens = capacity_sensitivity(cases, AS_OF, 60, "maximum-impact")
    assert any(pt["is_base"] and pt["capacity"] == 60 for pt in sens)
    assert sens[0]["capacity"] < sens[-1]["capacity"]
    assert any(pt["marginal_impact_per_min"] is not None for pt in sens)

    plan = day_plans(cases, AS_OF, 60)[2]
    r1 = simulate_plan_risk(plan, AS_OF, 60, trials=100, seed=42)
    r2 = simulate_plan_risk(plan, AS_OF, 60, trials=100, seed=42)
    assert r1 == r2
    assert 0.0 <= r1["plan_completion_prob_pct"] <= 100.0
    assert r1["p50_minutes"] <= r1["p90_minutes"] <= r1["p95_minutes"]

    empty_plan = day_plans(cases, AS_OF, 0)[2]
    r_empty = simulate_plan_risk(empty_plan, AS_OF, 0)
    assert r_empty["plan_completion_prob_pct"] == 100.0


@pytest.mark.django_db
def test_api_day_plan_and_historical_calibration(client, django_user_model):
    operator = django_user_model.objects.create_user("analyst", password="strong-password-123")
    csv_body = (
        b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
        b"C1,billing,2026-01-14T09:00:00Z,2026-01-15T12:00:00Z,90,30,open\n"
        b"C2,billing,2026-01-14T10:00:00Z,2026-01-15T12:00:00Z,70,30,open\n"
        b"C3,billing,2026-01-14T11:00:00Z,2026-01-15T12:00:00Z,50,30,open\n"
        b"C4,network,2026-01-14T12:00:00Z,2026-01-15T12:00:00Z,85,45,open\n"
    )
    import_csv(csv_body, "cal.csv", operator)
    comp = compare_backlog(as_of=AS_OF, days=2, capacity=60, actor=operator)
    assert comp.runs.filter(policy__name="sla_aware").exists()

    # Complete 3 billing cases with 1.5x actual effort to trigger category calibration.
    queue = publish_day(comp.runs.get(policy__name="sla_aware"), 1, operator)
    for item in queue.items.all():
        update_item(item, operator, "claim")
        update_item(item, operator, "complete", actual_minutes=int(item.planned_minutes * 1.5))

    cal = historical_effort_calibration()
    assert cal["total_samples"] >= 2
    assert cal["global_mean_ratio"] == pytest.approx(1.5, abs=0.05)

    url = reverse("api-day-plan", args=[comp.pk])
    assert client.get(url).status_code == 401
    client.force_login(operator)
    assert client.get(url, {"objective": "invalid"}).status_code == 400
    assert client.get(url, {"capacity": "bad"}).status_code == 400
    resp = client.get(url, {"objective": "maximum-impact", "capacity": 60})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["objective"] == "maximum-impact"
    assert len(payload["plans"]) == 4
    assert len(payload["selected"]) >= 1
    assert payload["risk"]["calibrated_from_history"] is True
    assert len(payload["sensitivity"]) >= 3


def test_evaluate_real_dataset_command_with_local_fixture(tmp_path):
    zip_path = tmp_path / "uci_fixture.zip"
    csv_text = (
        "number,opened_at,resolved_at,closed_at,sla_due,category,impact,priority\n"
        "INC001,01/03/2016 08:00,01/03/2016 09:00,01/03/2016 09:00,01/03/2016 12:00,Category 1,1 - High,1 - Critical\n"
        "INC002,01/03/2016 09:00,01/03/2016 10:30,01/03/2016 10:30,?,Category 2,2 - Medium,3 - Moderate\n"
        "INC003,01/03/2016 10:00,?,?,?,Category 1,3 - Low,4 - Low\n"
        ",bad_date,?,?,?,?,?,?\n"
    )
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("incident_event_log.csv", csv_text)

    out_json = StringIO()
    call_command("evaluate_real_dataset", cache=zip_path, no_download=True, as_json=True, stdout=out_json)
    data = json.loads(out_json.getvalue())
    assert data["stats"]["unique_incidents_total"] == 3
    assert data["stats"]["malformed_rows"] == 1
    assert {r["policy"] for r in data["policy_comparison"]} == {"fifo", "weighted", "sla_aware"}

    out_txt = StringIO()
    call_command("evaluate_real_dataset", cache=zip_path, no_download=True, stdout=out_txt)
    assert "Multi-day policy comparison" in out_txt.getvalue()

    with pytest.raises(CommandError):
        call_command("evaluate_real_dataset", cache=tmp_path / "missing.zip", no_download=True, stdout=StringIO())
