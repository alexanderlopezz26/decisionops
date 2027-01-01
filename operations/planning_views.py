"""Views and REST APIs for the Decision Center, Resource Planning, Scenario Lab, Calibration, and Connectors."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .calibration import (
    audit_uci_servicenow_dataset,
    chronological_backtest,
    load_real_operational_observations,
)
from .connectors import (
    build_sample_xlsx_bytes,
    import_mapped_tabular,
    probe_connector_connection,
    pull_remote_connector,
    sync_connector_records,
    validate_connector_url,
    verify_webhook_signature,
)
from .cpsat_adapter import cpsat_availability
from .management.commands.evaluate_real_dataset import DEFAULT_CACHE
from .models import (
    AuditEvent,
    Case,
    ColumnMappingPreset,
    ConnectorConfig,
    ImportBatch,
    PlanningProfile,
    Resource,
    SavedScenario,
    SimulationComparison,
    SyncRun,
    Team,
    WorkQueue,
)
from .planning_forms import (
    CaseEditForm,
    ColumnMappingPresetForm,
    ConnectorForm,
    MappedImportForm,
    PlanningProfileForm,
    ResourceEditForm,
    ResourceForm,
    ScenarioLabForm,
    TeamForm,
)
from .profiles import ensure_default_profiles, validate_custom_fields
from .resource_planner import (
    SOLVER_CHOICES,
    ResourceSpec,
    SoftWeights,
    build_resource_timeline,
    compare_resource_solvers,
    generate_conflict_alternatives,
    plan_with_resources,
    resources_from_models,
    tasks_from_cases,
)
from .scenario_lab import ScenarioConfig, run_scenario_comparison
from .simulation import compare_backlog
from .work_queue import QueueConflict, publish_resource_plan, queue_execution_analytics


def _active_resource_specs() -> list[ResourceSpec]:
    resources = list(Resource.objects.filter(is_active=True).select_related("team").order_by("code"))
    return resources_from_models(resources)


def _open_task_specs(limit: int = 300):
    cases = list(Case.objects.filter(status=Case.Status.OPEN).order_by("due_at", "external_id")[:limit])
    return tasks_from_cases(cases)


def _seed_sample_resources(actor=None) -> tuple[int, int]:
    """Idempotently seed realistic operational teams and specialists for immediate planning."""
    ensure_default_profiles()
    team_specs = (
        ("ops-core", "Core Operations", "Primary incident & billing response squad."),
        ("sec-net", "Security & Network", "High-severity security and infrastructure specialists."),
        ("logistics", "Logistics & Warehouse", "Order fulfillment and warehouse dispatch analysts."),
    )
    teams = {}
    t_created = 0
    for code, name, desc in team_specs:
        team, created = Team.objects.get_or_create(code=code, defaults={"name": name, "description": desc})
        teams[code] = team
        if created:
            t_created += 1

    resource_specs = (
        ("OP-ALICE", "Alice Vega", "ops-core", Resource.Shift.DAY, 0, 480, 480, 95, ["payments", "billing", "review", "tier2"], Decimal("62.00")),
        ("OP-BRUNO", "Bruno Ortiz", "sec-net", Resource.Shift.DAY, 0, 480, 480, 95, ["security", "network", "payments", "verification"], Decimal("75.00")),
        ("OP-CLARA", "Clara Silva", "logistics", Resource.Shift.DAY, 0, 480, 450, 90, ["logistics", "warehouse", "follow_up", "billing"], Decimal("54.00")),
        ("OP-DIEGO", "Diego Ruiz", "ops-core", Resource.Shift.SWING, 120, 600, 420, 90, ["payments", "security", "logistics", "review"], Decimal("68.00")),
    )
    r_created = 0
    for code, name, t_code, shift, s_start, s_end, cap, max_load, skills, cost in resource_specs:
        _, created = Resource.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "team": teams[t_code],
                "shift_name": shift,
                "shift_start_minute": s_start,
                "shift_end_minute": s_end,
                "daily_capacity_minutes": cap,
                "max_load_pct": max_load,
                "skills": skills,
                "hourly_cost": cost,
                "availability": {"available": True, "unavailable_windows": [[210, 240]]},
                "assignment_constraints": {"max_cases_per_day": 15},
            },
        )
        if created:
            r_created += 1
    if actor and (t_created or r_created):
        AuditEvent.objects.create(actor=actor, action="seed_sample_resources", entity_id=r_created)
    return t_created, r_created


def _parse_soft_weights(params) -> SoftWeights:
    defaults = SoftWeights()

    def _f(name: str, fallback: float) -> float:
        raw = params.get(name)
        if raw in (None, ""):
            return fallback
        try:
            return round(max(0.0, min(3.0, float(raw))), 2)
        except ValueError:
            return fallback

    return SoftWeights(
        impact=_f("w_impact", defaults.impact),
        sla=_f("w_sla", defaults.sla),
        balance=_f("w_balance", defaults.balance),
        cost=_f("w_cost", defaults.cost),
        preference=_f("w_preference", defaults.preference),
    )


@login_required
@require_http_methods(["GET", "POST"])
def decision_center(request):
    """Unified Operational Planning & Decision Intelligence workspace."""
    ensure_default_profiles()
    now = timezone.now()
    open_cases = Case.objects.filter(status=Case.Status.OPEN)
    open_count = open_cases.count()
    overdue_count = open_cases.filter(due_at__lt=now).count()
    resources = list(Resource.objects.filter(is_active=True).select_related("team").order_by("code"))
    total_capacity = sum(r.daily_capacity_minutes for r in resources)
    latest_comparison = SimulationComparison.objects.defer("input_snapshot").order_by("-pk").first()
    latest_queue = WorkQueue.objects.select_related("policy", "approved_by").order_by("-pk").first()
    queue_analytics = queue_execution_analytics(latest_queue) if latest_queue else None

    params = request.POST if request.method == "POST" else request.GET
    selected_solver = (params.get("solver") or "sla_aware").strip()
    if selected_solver not in SOLVER_CHOICES or selected_solver == "cpsat":
        selected_solver = "sla_aware"
    strict_sla = (params.get("strict_sla") or "") in {"1", "true", "on"}
    soft_weights = _parse_soft_weights(params)

    tasks = _open_task_specs(limit=250)
    res_specs = resources_from_models(resources)
    solver_comparison = None
    active_plan = None
    conflict_alternatives = []
    resource_timeline = None

    if tasks and res_specs:
        solver_comparison = compare_resource_solvers(
            tasks,
            res_specs,
            as_of=now,
            solvers=("fifo", "weighted", "sla_aware", "exact_bnb", "heuristic_ls"),
            strict_sla=strict_sla,
            soft_weights=soft_weights,
        )
        active_plan = solver_comparison["plans"].get(selected_solver)
        if active_plan is not None:
            resource_timeline = build_resource_timeline(active_plan, res_specs)
            if active_plan.conflicts:
                conflict_alternatives = generate_conflict_alternatives(
                    tasks, res_specs, active_plan, as_of=now, soft_weights=soft_weights
                )

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "seed_resources":
            t_cnt, r_cnt = _seed_sample_resources(request.user)
            messages.success(request, f"Sample operational teams ({t_cnt}) and resources ({r_cnt}) ready.")
            return redirect("decision-center")
        if action == "publish_resource_plan" and active_plan and active_plan.assignments:
            cap = max(60, min(1440, total_capacity or 480))
            comparison = compare_backlog(as_of=now, days=1, capacity=cap, actor=request.user)
            try:
                queue = publish_resource_plan(
                    comparison.pk,
                    active_plan,
                    request.user,
                    approval_notes=request.POST.get("approval_notes", ""),
                    approve=True,
                )
                messages.success(request, f"Approved and published resource plan as Queue {queue.pk}.")
                return redirect("work-queue", pk=queue.pk)
            except QueueConflict as exc:
                messages.error(request, str(exc))
                return redirect("decision-center")

    real_obs = load_real_operational_observations()
    real_cal = chronological_backtest(real_obs, data_source="real_operations")

    return render(
        request,
        "decision_center.html",
        {
            "dc_section": "overview",
            "open_count": open_count,
            "overdue_count": overdue_count,
            "import_count": ImportBatch.objects.count(),
            "resource_count": len(resources),
            "team_count": Team.objects.filter(is_active=True).count(),
            "total_capacity": total_capacity,
            "latest_comparison": latest_comparison,
            "latest_queue": latest_queue,
            "queue_analytics": queue_analytics,
            "solver_comparison": solver_comparison,
            "active_plan": active_plan,
            "conflict_alternatives": conflict_alternatives,
            "resource_timeline": resource_timeline,
            "soft_weights": soft_weights,
            "selected_solver": selected_solver,
            "strict_sla": strict_sla,
            "solver_choices": [(k, v) for k, v in SOLVER_CHOICES.items() if k != "cpsat"],
            "cpsat": cpsat_availability(),
            "real_cal": real_cal,
            "profiles": PlanningProfile.objects.all(),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def resources_workspace(request):
    """Manage planning profiles, teams, skills, shifts, capacity, and cost constraints."""
    ensure_default_profiles()
    team_form = TeamForm()
    res_form = ResourceForm()
    profile_form = PlanningProfileForm()

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "seed_resources":
            t_cnt, r_cnt = _seed_sample_resources(request.user)
            messages.success(request, f"Sample operational teams ({t_cnt}) and resources ({r_cnt}) ready.")
            return redirect("dc-resources")
        if action == "create_team":
            team_form = TeamForm(request.POST)
            if team_form.is_valid():
                try:
                    team = Team.objects.create(**team_form.cleaned_data)
                    AuditEvent.objects.create(actor=request.user, action="create_team", entity_id=team.pk)
                    messages.success(request, f"Team '{team.name}' created.")
                    return redirect("dc-resources")
                except IntegrityError:
                    team_form.add_error("code", "A team with this code already exists.")
        elif action == "create_resource":
            res_form = ResourceForm(request.POST)
            if res_form.is_valid():
                cd = res_form.cleaned_data
                skills = [s.strip().lower() for s in (cd["skills"] or "").split(",") if s.strip()]
                ac = {"max_cases_per_day": cd["max_cases_per_day"]} if cd.get("max_cases_per_day") else {}
                try:
                    res = Resource.objects.create(
                        code=cd["code"],
                        name=cd["name"],
                        team=cd["team"],
                        shift_name=cd["shift_name"],
                        shift_start_minute=cd["shift_start_minute"],
                        shift_end_minute=cd["shift_end_minute"],
                        daily_capacity_minutes=cd["daily_capacity_minutes"],
                        max_load_pct=cd["max_load_pct"],
                        skills=skills,
                        hourly_cost=cd["hourly_cost"],
                        availability={"available": True},
                        assignment_constraints=ac,
                    )
                    AuditEvent.objects.create(actor=request.user, action="create_resource", entity_id=res.pk)
                    messages.success(request, f"Resource '{res.code}' created.")
                    return redirect("dc-resources")
                except IntegrityError:
                    res_form.add_error("code", "A resource with this code already exists.")
        elif action == "create_profile":
            profile_form = PlanningProfileForm(request.POST)
            if profile_form.is_valid():
                cd = profile_form.cleaned_data
                try:
                    prof = PlanningProfile.objects.create(
                        slug=cd["slug"],
                        name=cd["name"],
                        domain=cd["domain"],
                        description=cd["description"],
                        schema_config=profile_form.build_schema_config(),
                        is_default=False,
                    )
                    AuditEvent.objects.create(actor=request.user, action="create_profile", entity_id=prof.pk)
                    messages.success(request, f"Planning profile '{prof.name}' created.")
                    return redirect("dc-resources")
                except IntegrityError:
                    profile_form.add_error("slug", "A planning profile with this slug already exists.")
        elif action == "toggle_resource":
            res = get_object_or_404(Resource, pk=request.POST.get("resource_id"))
            res.is_active = not res.is_active
            res.save(update_fields=["is_active"])
            AuditEvent.objects.create(actor=request.user, action="toggle_resource", entity_id=res.pk)
            messages.success(request, f"Resource '{res.code}' status updated.")
            return redirect("dc-resources")

    resources = Resource.objects.select_related("team").order_by("code")
    teams = Team.objects.order_by("name")
    profiles = PlanningProfile.objects.all()
    return render(
        request,
        "dc_resources.html",
        {
            "dc_section": "resources",
            "team_form": team_form,
            "res_form": res_form,
            "profile_form": profile_form,
            "resources": resources,
            "teams": teams,
            "profiles": profiles,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def resource_edit_view(request, pk):
    """Edit full resource availability, blackout windows, weekdays, skills, and constraints."""
    res = get_object_or_404(Resource.objects.select_related("team"), pk=pk)
    avail = res.availability if isinstance(res.availability, dict) else {}
    ac = res.assignment_constraints if isinstance(res.assignment_constraints, dict) else {}
    raw_windows = avail.get("unavailable_windows") or []
    win_str = ", ".join(f"{w[0]}-{w[1]}" for w in raw_windows if isinstance(w, (list, tuple)) and len(w) == 2)
    weekdays = [str(d) for d in (avail.get("weekdays") or [0, 1, 2, 3, 4, 5, 6])]

    initial = {
        "name": res.name,
        "team": res.team_id,
        "shift_name": res.shift_name,
        "shift_start_minute": res.shift_start_minute,
        "shift_end_minute": res.shift_end_minute,
        "daily_capacity_minutes": res.daily_capacity_minutes,
        "max_load_pct": res.max_load_pct,
        "skills": ", ".join(res.skills or []),
        "hourly_cost": res.hourly_cost,
        "is_active": res.is_active,
        "available": bool(avail.get("available", True)),
        "weekdays": weekdays,
        "unavailable_windows": win_str,
        "max_cases_per_day": ac.get("max_cases_per_day"),
        "excluded_categories": ", ".join(ac.get("excluded_categories") or []),
        "preferred_work_types": ", ".join(ac.get("preferred_work_types") or []),
    }
    form = ResourceEditForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        res.name = cd["name"]
        res.team = cd["team"]
        res.shift_name = cd["shift_name"]
        res.shift_start_minute = cd["shift_start_minute"]
        res.shift_end_minute = cd["shift_end_minute"]
        res.daily_capacity_minutes = cd["daily_capacity_minutes"]
        res.max_load_pct = cd["max_load_pct"]
        res.skills = [s.strip().lower() for s in (cd["skills"] or "").split(",") if s.strip()]
        res.hourly_cost = cd["hourly_cost"]
        res.is_active = bool(cd["is_active"])
        res.availability = {
            "available": bool(cd["available"]),
            "weekdays": [int(d) for d in (cd["weekdays"] or [])] or [0, 1, 2, 3, 4, 5, 6],
            "unavailable_windows": cd.get("parsed_unavailable_windows") or [],
        }
        new_ac = {}
        if cd.get("max_cases_per_day"):
            new_ac["max_cases_per_day"] = cd["max_cases_per_day"]
        excl = [c.strip() for c in (cd.get("excluded_categories") or "").split(",") if c.strip()]
        if excl:
            new_ac["excluded_categories"] = excl
        prefs = [w.strip().lower() for w in (cd.get("preferred_work_types") or "").split(",") if w.strip()]
        if prefs:
            new_ac["preferred_work_types"] = prefs
        res.assignment_constraints = new_ac
        res.save()
        AuditEvent.objects.create(actor=request.user, action="update_resource", entity_id=res.pk)
        messages.success(request, f"Resource '{res.code}' updated.")
        return redirect("dc-resources")

    return render(
        request,
        "dc_resource_edit.html",
        {"dc_section": "resources", "resource": res, "form": form},
    )


@login_required
@require_http_methods(["GET", "POST"])
def case_editor(request, pk=None):
    """Profile-driven operational Case creation and editing."""
    ensure_default_profiles()
    profiles = list(PlanningProfile.objects.all())
    case = get_object_or_404(Case.objects.select_related("profile", "assigned_resource"), pk=pk) if pk else None

    requested_slug = (request.GET.get("profile") or "").strip()
    active_profile = None
    if requested_slug:
        active_profile = next((p for p in profiles if p.slug == requested_slug), None)
    if active_profile is None and case is not None and case.profile is not None:
        active_profile = case.profile
    if active_profile is None:
        active_profile = next((p for p in profiles if p.is_default), profiles[0] if profiles else None)

    now = timezone.now().replace(second=0, microsecond=0)
    if case is not None:
        c_rules = case.constraints if isinstance(case.constraints, dict) else {}
        initial = {
            "profile": active_profile.pk if active_profile else None,
            "external_id": case.external_id,
            "category": case.category,
            "status": case.status,
            "created_at": case.created_at,
            "due_at": case.due_at,
            "impact": case.impact,
            "estimated_effort_minutes": case.estimated_effort_minutes,
            "work_type": case.work_type,
            "priority": case.priority,
            "sla_target_minutes": case.sla_target_minutes,
            "cost": case.cost,
            "required_skills": ", ".join(case.required_skills or []),
            "dependencies": ", ".join(case.dependencies or []),
            "earliest_start_minute": c_rules.get("earliest_start_minute", 0),
            "latest_finish_minute": c_rules.get("latest_finish_minute", 1440),
            "required_team": c_rules.get("required_team", ""),
            "preferred_team": c_rules.get("preferred_team", ""),
            "allowed_shifts": ", ".join(c_rules.get("allowed_shifts") or []),
            "assigned_resource": case.assigned_resource_id,
        }
        for cname, cval in (case.custom_fields or {}).items():
            initial[f"custom__{cname}"] = cval
    else:
        initial = {
            "profile": active_profile.pk if active_profile else None,
            "created_at": now,
            "due_at": now + timedelta(hours=8),
            "status": Case.Status.OPEN,
            "priority": Case.Priority.MEDIUM,
            "impact": 65,
            "estimated_effort_minutes": 45,
        }

    form = CaseEditForm(request.POST or None, initial=initial, active_profile=active_profile)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        chosen_profile = cd.get("profile") or active_profile
        raw_custom = {
            name: cd.get(f"custom__{name}")
            for name in form.custom_field_names
            if cd.get(f"custom__{name}") not in (None, "")
        }
        try:
            cleaned_custom = validate_custom_fields(chosen_profile, raw_custom)
        except ValueError as exc:
            form.add_error(None, str(exc))
            cleaned_custom = None

        if cleaned_custom is not None:
            constraints = {}
            if cd.get("earliest_start_minute"):
                constraints["earliest_start_minute"] = cd["earliest_start_minute"]
            if cd.get("latest_finish_minute") and cd["latest_finish_minute"] < 1440:
                constraints["latest_finish_minute"] = cd["latest_finish_minute"]
            if cd.get("required_team"):
                constraints["required_team"] = cd["required_team"].strip()
            if cd.get("preferred_team"):
                constraints["preferred_team"] = cd["preferred_team"].strip()
            shifts = [s.strip().lower() for s in (cd.get("allowed_shifts") or "").split(",") if s.strip()]
            if shifts:
                constraints["allowed_shifts"] = shifts

            fields_payload = {
                "external_id": cd["external_id"].strip(),
                "category": cd["category"].strip(),
                "status": cd["status"],
                "created_at": cd["created_at"],
                "due_at": cd["due_at"],
                "impact": cd["impact"],
                "estimated_effort_minutes": cd["estimated_effort_minutes"],
                "profile": chosen_profile,
                "work_type": (cd.get("work_type") or "incident").strip() or "incident",
                "priority": cd.get("priority") or Case.Priority.MEDIUM,
                "sla_target_minutes": cd.get("sla_target_minutes"),
                "cost": cd.get("cost") if cd.get("cost") is not None else Decimal("0.00"),
                "required_skills": [s.strip().lower() for s in (cd.get("required_skills") or "").split(",") if s.strip()],
                "dependencies": [d.strip() for d in (cd.get("dependencies") or "").split(",") if d.strip()],
                "constraints": constraints,
                "assigned_resource": cd.get("assigned_resource"),
                "custom_fields": cleaned_custom,
            }
            try:
                if case is None:
                    manual_checksum = hashlib.sha256(b"decisionops-manual-case-entry").hexdigest()
                    batch, _ = ImportBatch.objects.get_or_create(
                        checksum=manual_checksum,
                        defaults={"source_name": "Manual workspace entry"},
                    )
                    case = Case.objects.create(source_batch=batch, **fields_payload)
                    batch.valid_count = Case.objects.filter(source_batch=batch).count()
                    batch.save(update_fields=["valid_count"])
                    AuditEvent.objects.create(actor=request.user, action="create_case", entity_id=case.pk)
                    messages.success(request, f"Case '{case.external_id}' created.")
                else:
                    for key, val in fields_payload.items():
                        setattr(case, key, val)
                    case.save()
                    AuditEvent.objects.create(actor=request.user, action="update_case", entity_id=case.pk)
                    messages.success(request, f"Case '{case.external_id}' updated.")
                return redirect("backlog")
            except IntegrityError:
                form.add_error("external_id", "A case with this external ID already exists.")

    return render(
        request,
        "case_form.html",
        {
            "case": case,
            "form": form,
            "profiles": profiles,
            "active_profile": active_profile,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def scenario_lab_view(request):
    """Interactive Scenario & Simulation Laboratory connected directly to plan publication & persistence."""
    now = timezone.now()
    resources = list(Resource.objects.filter(is_active=True).select_related("team").order_by("code"))
    tasks = _open_task_specs(limit=250)

    if request.method == "POST" and request.POST.get("action") == "delete_scenario":
        saved = get_object_or_404(SavedScenario, pk=request.POST.get("scenario_id"))
        label = saved.name
        saved.delete()
        AuditEvent.objects.create(actor=request.user, action="delete_scenario", entity_id=0)
        messages.success(request, f"Deleted saved scenario '{label}'.")
        return redirect("dc-scenario-lab")

    loaded_saved = None
    initial_data = None
    disabled_codes: tuple[str, ...] = ()
    if request.method == "GET" and request.GET.get("load"):
        loaded_saved = SavedScenario.objects.filter(pk=request.GET.get("load")).first()
        if loaded_saved and isinstance(loaded_saved.config, dict):
            initial_data = dict(loaded_saved.config)
            disabled_codes = tuple(str(c) for c in (loaded_saved.config.get("disabled_resources") or []))
    elif request.method == "POST":
        disabled_codes = tuple(request.POST.getlist("disabled_resources"))

    form = ScenarioLabForm(request.POST if request.method == "POST" else None, initial=initial_data)

    result = None
    if tasks and resources:
        if form.is_bound and form.is_valid():
            cd = form.cleaned_data
            cfg = ScenarioConfig(
                name=cd["name"],
                solver=cd["solver"],
                capacity_scale=cd["capacity_scale"],
                disabled_resources=disabled_codes,
                shift_delta_minutes=cd["shift_delta_minutes"],
                duration_multiplier=cd["duration_multiplier"],
                deadline_shift_minutes=cd["deadline_shift_minutes"],
                priority_boost_category=cd["priority_boost_category"],
                cost_multiplier=cd["cost_multiplier"],
                strict_sla=cd["strict_sla"],
                enforce_skills=cd["enforce_skills"],
                inject_burst_count=cd["inject_burst_count"],
                inject_burst_effort=cd["inject_burst_effort"],
                inject_burst_impact=cd["inject_burst_impact"],
            )
            dist = cd["distribution"]
            arr_rate = cd["arrival_rate_per_hour"]
        elif initial_data:
            cfg = ScenarioConfig(
                name=str(initial_data.get("name") or "Loaded Scenario")[:80],
                solver=str(initial_data.get("solver") or "sla_aware"),
                capacity_scale=float(initial_data.get("capacity_scale", 1.0)),
                disabled_resources=disabled_codes,
                shift_delta_minutes=int(initial_data.get("shift_delta_minutes", 0)),
                duration_multiplier=float(initial_data.get("duration_multiplier", 1.0)),
                deadline_shift_minutes=int(initial_data.get("deadline_shift_minutes", 0)),
                priority_boost_category=str(initial_data.get("priority_boost_category") or ""),
                cost_multiplier=float(initial_data.get("cost_multiplier", 1.0)),
                strict_sla=bool(initial_data.get("strict_sla", False)),
                enforce_skills=bool(initial_data.get("enforce_skills", True)),
                inject_burst_count=int(initial_data.get("inject_burst_count", 0)),
                inject_burst_effort=int(initial_data.get("inject_burst_effort", 45)),
                inject_burst_impact=int(initial_data.get("inject_burst_impact", 85)),
            )
            dist = str(initial_data.get("distribution") or "lognormal")
            arr_rate = float(initial_data.get("arrival_rate_per_hour", 0.0))
        else:
            cfg = ScenarioConfig()
            dist = "lognormal"
            arr_rate = 0.0

        result = run_scenario_comparison(
            tasks,
            resources_from_models(resources),
            as_of=now,
            scenario=cfg,
            distribution=dist,
            arrival_rate_per_hour=arr_rate,
        )

        if request.method == "POST" and form.is_valid() and request.POST.get("save_scenario") == "1":
            cd = form.cleaned_data
            saved_obj, _ = SavedScenario.objects.update_or_create(
                name=cd["name"].strip(),
                defaults={
                    "created_by": request.user,
                    "config": {
                        "name": cd["name"].strip(),
                        "solver": cd["solver"],
                        "capacity_scale": cd["capacity_scale"],
                        "disabled_resources": list(disabled_codes),
                        "shift_delta_minutes": cd["shift_delta_minutes"],
                        "duration_multiplier": cd["duration_multiplier"],
                        "deadline_shift_minutes": cd["deadline_shift_minutes"],
                        "priority_boost_category": cd["priority_boost_category"],
                        "cost_multiplier": cd["cost_multiplier"],
                        "strict_sla": cd["strict_sla"],
                        "enforce_skills": cd["enforce_skills"],
                        "inject_burst_count": cd["inject_burst_count"],
                        "inject_burst_effort": cd["inject_burst_effort"],
                        "inject_burst_impact": cd["inject_burst_impact"],
                        "distribution": cd["distribution"],
                        "arrival_rate_per_hour": cd["arrival_rate_per_hour"],
                    },
                    "summary_metrics": {
                        "solver": cfg.solver,
                        "scheduled_delta": result["deltas"]["scheduled"],
                        "on_time_delta": result["deltas"]["on_time"],
                        "impact_delta": result["deltas"]["total_impact"],
                        "cost_delta": result["deltas"]["total_cost"],
                        "stability_pct": result["diff"]["plan_stability_pct"],
                        "fits_prob_pct": result["stress_test"]["fits_capacity_prob_pct"],
                    },
                },
            )
            AuditEvent.objects.create(actor=request.user, action="save_scenario", entity_id=saved_obj.pk)
            messages.success(request, f"Saved scenario '{saved_obj.name}' for side-by-side comparison.")

        if request.method == "POST" and request.POST.get("publish_scenario") == "1" and result["scenario"].assignments:
            eff_cap = max(60, min(1440, result["scenario"].metrics["total_capacity_minutes"] or 480))
            comparison = compare_backlog(as_of=now, days=1, capacity=eff_cap, actor=request.user)
            try:
                queue = publish_resource_plan(
                    comparison.pk,
                    result["scenario"],
                    request.user,
                    approval_notes=f"Published from Scenario Lab: {cfg.name}",
                    approve=True,
                )
                messages.success(request, f"Scenario '{cfg.name}' approved and published as Queue {queue.pk}.")
                return redirect("work-queue", pk=queue.pk)
            except QueueConflict as exc:
                messages.error(request, str(exc))

    saved_scenarios = list(SavedScenario.objects.select_related("created_by")[:12])
    return render(
        request,
        "dc_scenario_lab.html",
        {
            "dc_section": "scenario-lab",
            "form": form,
            "resources": resources,
            "disabled_codes": set(disabled_codes),
            "task_count": len(tasks),
            "result": result,
            "saved_scenarios": saved_scenarios,
            "loaded_saved": loaded_saved,
        },
    )


@login_required
@require_GET
def calibration_view(request):
    """Chronological uncertainty calibration & backtesting (Real Ops vs UCI Dataset separated)."""
    real_obs = load_real_operational_observations()
    real_report = chronological_backtest(real_obs, data_source="real_operations")

    include_dataset = request.GET.get("include_dataset") == "1"
    dataset_audit = None
    dataset_cached = DEFAULT_CACHE.is_file()
    if include_dataset and dataset_cached:
        dataset_audit = audit_uci_servicenow_dataset(Path(DEFAULT_CACHE), max_incidents=500)

    return render(
        request,
        "dc_calibration.html",
        {
            "dc_section": "calibration",
            "real_report": real_report,
            "dataset_cached": dataset_cached,
            "dataset_audit": dataset_audit,
        },
    )


@login_required
@require_GET
def connector_sample_xlsx(request):
    """Download a pure-Python .xlsx sample file ready for mapped Excel import testing."""
    data = build_sample_xlsx_bytes()
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="decisionops-mapped-sample.xlsx"'
    return response


@login_required
@require_http_methods(["GET", "POST"])
def connectors_view(request):
    """Operational connectors hub: CSV/Excel mapped imports, ServiceNow, Jira, REST, Webhooks."""
    ensure_default_profiles()
    import_form = MappedImportForm()
    conn_form = ConnectorForm()
    preset_form = ColumnMappingPresetForm()
    import_result = None

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "mapped_import":
            import_form = MappedImportForm(request.POST, request.FILES)
            if import_form.is_valid():
                upload = import_form.cleaned_data["file"]
                try:
                    import_result = import_mapped_tabular(
                        upload.read(),
                        upload.name,
                        preset=import_form.cleaned_data["preset"],
                        profile=import_form.cleaned_data["profile"],
                        actor=request.user,
                        dry_run=import_form.cleaned_data["dry_run"],
                    )
                    if import_result["dry_run"]:
                        messages.info(
                            request,
                            f"Simulation preview: {import_result['valid_count']} valid rows, {import_result['rejected_count']} rejected.",
                        )
                    else:
                        messages.success(
                            request,
                            f"Imported {import_result['created_count']} new and {import_result['updated_count']} updated cases.",
                        )
                except ValueError as exc:
                    import_form.add_error("file", str(exc))
        elif action == "create_preset":
            preset_form = ColumnMappingPresetForm(request.POST)
            if preset_form.is_valid():
                cd = preset_form.cleaned_data
                col_map, defaults = preset_form.build_mapping()
                try:
                    preset = ColumnMappingPreset.objects.create(
                        name=cd["name"].strip(),
                        profile=cd["profile"],
                        file_format=cd["file_format"],
                        column_map=col_map,
                        defaults=defaults,
                    )
                    AuditEvent.objects.create(actor=request.user, action="create_mapping_preset", entity_id=preset.pk)
                    messages.success(request, f"Mapping preset '{preset.name}' saved.")
                    return redirect("dc-connectors")
                except IntegrityError:
                    preset_form.add_error("name", "A mapping preset with this name already exists.")
        elif action == "create_connector":
            conn_form = ConnectorForm(request.POST)
            if conn_form.is_valid():
                cd = conn_form.cleaned_data
                try:
                    cleaned_url = validate_connector_url(cd["base_url"]) if cd["base_url"] else ""
                    conn = ConnectorConfig.objects.create(
                        name=cd["name"],
                        connector_type=cd["connector_type"],
                        profile=cd["profile"],
                        base_url=cleaned_url,
                        auth_mode=cd["auth_mode"],
                        auth_secret_ref=cd["auth_secret_ref"],
                        sync_mode=cd["sync_mode"],
                        write_permitted=False,
                        sandbox_verified=False,
                    )
                    AuditEvent.objects.create(actor=request.user, action="create_connector", entity_id=conn.pk)
                    messages.success(request, f"Connector '{conn.name}' configured in {conn.get_sync_mode_display()} mode.")
                    return redirect("dc-connectors")
                except (ValueError, IntegrityError) as exc:
                    conn_form.add_error(None, str(exc))
        elif action == "test_connection":
            conn = get_object_or_404(ConnectorConfig, pk=request.POST.get("connector_id"))
            probe = probe_connector_connection(conn)
            if probe["ok"]:
                messages.success(
                    request,
                    f"Connector '{conn.name}' responded HTTP {probe['status_code']} ({probe['sample_count']} records detected, {probe['attempts']} attempt(s)).",
                )
            else:
                messages.error(request, f"Connection test failed for '{conn.name}': {probe['error']}")
            return redirect("dc-connectors")
        elif action == "pull_remote":
            conn = get_object_or_404(ConnectorConfig, pk=request.POST.get("connector_id"))
            try:
                run = pull_remote_connector(conn, actor=request.user)
                messages.success(
                    request,
                    f"Remote sync #{run.pk} ({run.get_mode_display()}): {run.created_count} created, {run.updated_count} updated, {run.unchanged_count} unchanged, {run.rejected_count} rejected.",
                )
            except Exception as exc:
                messages.error(request, f"Remote pull failed for '{conn.name}': {exc}")
            return redirect("dc-connectors")
        elif action == "simulate_sample_sync":
            conn = get_object_or_404(ConnectorConfig, pk=request.POST.get("connector_id"))
            now_iso = timezone.now().isoformat()
            if conn.connector_type == ConnectorConfig.ConnectorType.SERVICENOW:
                sample_records = [
                    {
                        "number": "SNOW-SIM-001",
                        "category": "payments",
                        "opened_at": now_iso,
                        "priority": "2 - High",
                        "impact": "1 - High",
                        "incident_state": "In Progress",
                        "assignment_group": "payments,tier2",
                        "u_estimated_minutes": 45,
                        "sys_updated_on": now_iso,
                    },
                    {
                        "number": "SNOW-SIM-002",
                        "category": "security",
                        "opened_at": now_iso,
                        "priority": "1 - Critical",
                        "impact": "1 - High",
                        "incident_state": "New",
                        "assignment_group": "security,network",
                        "u_estimated_minutes": 30,
                        "sys_updated_on": now_iso,
                    },
                ]
            elif conn.connector_type == ConnectorConfig.ConnectorType.JIRA:
                sample_records = [
                    {
                        "key": "OPS-101",
                        "fields": {
                            "issuetype": {"name": "Incident"},
                            "priority": {"name": "High"},
                            "created": now_iso,
                            "timeoriginalestimate": 2700,
                            "labels": ["payments", "tier2"],
                            "status": {"statusCategory": {"key": "indeterminate"}},
                            "updated": now_iso,
                        },
                    }
                ]
            else:
                sample_records = [
                    {
                        "external_id": "REST-SIM-001",
                        "category": "billing",
                        "created_at": now_iso,
                        "impact": 80,
                        "estimated_effort_minutes": 35,
                        "status": "open",
                        "required_skills": ["billing"],
                        "updated_at": now_iso,
                    }
                ]
            run = sync_connector_records(
                conn,
                sample_records,
                mode=SyncRun.Mode.SIMULATION,
                idempotency_key=f"sim-{conn.pk}-{int(timezone.now().timestamp())}",
                actor=request.user,
            )
            messages.success(
                request,
                f"Simulation sync #{run.pk} completed: {run.created_count} would create, {run.updated_count} would update, {run.unchanged_count} unchanged.",
            )
            return redirect("dc-connectors")

    connectors = ConnectorConfig.objects.select_related("profile").order_by("name")
    sync_runs = SyncRun.objects.select_related("connector").order_by("-started_at")[:20]
    presets = ColumnMappingPreset.objects.select_related("profile").order_by("name")
    return render(
        request,
        "dc_connectors.html",
        {
            "dc_section": "connectors",
            "import_form": import_form,
            "conn_form": conn_form,
            "preset_form": preset_form,
            "import_result": import_result,
            "connectors": connectors,
            "sync_runs": sync_runs,
            "presets": presets,
        },
    )


# ---------------------------------------------------------------------------
# JSON REST APIs (/api/v1/...)
# ---------------------------------------------------------------------------


def _api_auth(view):
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required."}, status=401)
        return view(request, *args, **kwargs)

    return wrapped


@_api_auth
@require_http_methods(["GET", "POST"])
def api_resources(request):
    if request.method == "GET":
        rows = [
            {
                "id": r.pk,
                "code": r.code,
                "name": r.name,
                "team": r.team.code if r.team_id else "",
                "shift_name": r.shift_name,
                "shift_start_minute": r.shift_start_minute,
                "shift_end_minute": r.shift_end_minute,
                "daily_capacity_minutes": r.daily_capacity_minutes,
                "max_load_pct": r.max_load_pct,
                "skills": r.skills,
                "hourly_cost": float(r.hourly_cost),
                "is_active": r.is_active,
            }
            for r in Resource.objects.select_related("team").order_by("code")
        ]
        return JsonResponse({"count": len(rows), "results": rows})

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"error": "Expected a JSON object."}, status=400)
    form = ResourceForm(payload)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    cd = form.cleaned_data
    skills = [s.strip().lower() for s in (cd["skills"] or "").split(",") if s.strip()]
    try:
        res = Resource.objects.create(
            code=cd["code"],
            name=cd["name"],
            team=cd["team"],
            shift_name=cd["shift_name"],
            shift_start_minute=cd["shift_start_minute"],
            shift_end_minute=cd["shift_end_minute"],
            daily_capacity_minutes=cd["daily_capacity_minutes"],
            max_load_pct=cd["max_load_pct"],
            skills=skills,
            hourly_cost=cd["hourly_cost"],
            availability={"available": True},
        )
    except IntegrityError:
        return JsonResponse({"error": "Resource code already exists."}, status=409)
    AuditEvent.objects.create(actor=request.user, action="api_create_resource", entity_id=res.pk)
    return JsonResponse({"id": res.pk, "code": res.code}, status=201)


@_api_auth
@require_POST
def api_resource_plan(request):
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"error": "Expected a JSON object."}, status=400)

    solver = str(payload.get("solver") or "sla_aware")
    strict_sla = bool(payload.get("strict_sla", False))
    as_of = timezone.now()
    if payload.get("as_of"):
        try:
            as_of = datetime.fromisoformat(str(payload["as_of"]).replace("Z", "+00:00"))
        except ValueError:
            return JsonResponse({"error": "Invalid as_of timestamp."}, status=400)

    tasks = _open_task_specs(limit=250)
    resources = _active_resource_specs()
    soft_weights = _parse_soft_weights(payload.get("soft_weights") if isinstance(payload.get("soft_weights"), dict) else payload)
    try:
        plan = plan_with_resources(
            tasks,
            resources,
            as_of=as_of,
            solver=solver,
            strict_sla=strict_sla,
            soft_weights=soft_weights,
            allow_fallback=True,
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    alternatives = generate_conflict_alternatives(tasks, resources, plan, as_of=as_of, soft_weights=soft_weights)
    return JsonResponse(
        {
            "solver": plan.solver,
            "solver_label": plan.solver_label,
            "feasible_all": plan.feasible_all,
            "hard_violations": plan.hard_violations,
            "elapsed_ms": plan.elapsed_ms,
            "metrics": plan.metrics,
            "per_resource": plan.per_resource,
            "assignments": [
                {
                    "external_id": a.task.external_id,
                    "resource_code": a.resource_code,
                    "start_minute": a.start_minute,
                    "end_minute": a.end_minute,
                    "on_time": a.on_time,
                    "execution_cost": a.execution_cost,
                    "reason": a.reason,
                }
                for a in plan.assignments
            ],
            "conflicts": [
                {
                    "external_id": c.external_id,
                    "code": c.code,
                    "hard_constraint": c.hard_constraint,
                    "reason": c.reason,
                    "recommendation": c.recommendation,
                }
                for c in plan.conflicts
            ],
            "recommendations": plan.recommendations,
            "alternatives": alternatives,
            "cpsat": cpsat_availability(),
        }
    )


@_api_auth
@require_POST
def api_scenario_lab(request):
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"error": "Expected a JSON object."}, status=400)

    cfg = ScenarioConfig(
        name=str(payload.get("name") or "API Scenario")[:80],
        solver=str(payload.get("solver") or "sla_aware"),
        capacity_scale=float(payload.get("capacity_scale", 1.0)),
        disabled_resources=tuple(str(c) for c in (payload.get("disabled_resources") or [])),
        shift_delta_minutes=int(payload.get("shift_delta_minutes", 0)),
        duration_multiplier=float(payload.get("duration_multiplier", 1.0)),
        deadline_shift_minutes=int(payload.get("deadline_shift_minutes", 0)),
        cost_multiplier=float(payload.get("cost_multiplier", 1.0)),
        strict_sla=bool(payload.get("strict_sla", False)),
        enforce_skills=bool(payload.get("enforce_skills", True)),
        inject_burst_count=int(payload.get("inject_burst_count", 0)),
    )
    tasks = _open_task_specs(limit=250)
    resources = _active_resource_specs()
    try:
        res = run_scenario_comparison(
            tasks,
            resources,
            as_of=timezone.now(),
            scenario=cfg,
            distribution=str(payload.get("distribution") or "lognormal"),
            arrival_rate_per_hour=float(payload.get("arrival_rate_per_hour", 0.0)),
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "scenario_name": res["scenario_name"],
            "solver": res["solver"],
            "baseline_metrics": res["baseline"].metrics,
            "scenario_metrics": res["scenario"].metrics,
            "deltas": res["deltas"],
            "diff": res["diff"],
            "duration_sweep": res["duration_sweep"],
            "stress_test": res["stress_test"],
        }
    )


@_api_auth
@require_GET
def api_calibration(request):
    real_obs = load_real_operational_observations()
    report = chronological_backtest(real_obs, data_source="real_operations")
    return JsonResponse(report)


@csrf_exempt
@require_POST
def api_connector_webhook(request, pk):
    """HMAC-authenticated inbound webhook receiver with idempotency & simulation support."""
    connector = get_object_or_404(ConnectorConfig, pk=pk, is_active=True)
    raw_body = request.body or b""
    sig = request.META.get("HTTP_X_DECISIONOPS_SIGNATURE", "")
    if connector.auth_mode == ConnectorConfig.AuthMode.HMAC_WEBHOOK:
        if not verify_webhook_signature(connector, raw_body, sig):
            return JsonResponse({"error": "Invalid webhook signature."}, status=401)
    elif not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication or HMAC webhook secret required."}, status=401)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"error": "Expected valid JSON body."}, status=400)

    records = payload if isinstance(payload, list) else (payload.get("records") or [payload])
    idem_key = request.META.get("HTTP_X_IDEMPOTENCY_KEY", "")
    mode = (
        SyncRun.Mode.SIMULATION
        if connector.sync_mode == ConnectorConfig.SyncMode.SIMULATION
        else SyncRun.Mode.WEBHOOK
    )
    run = sync_connector_records(
        connector,
        records,
        mode=mode,
        idempotency_key=idem_key,
        actor=request.user if request.user.is_authenticated else None,
    )
    return JsonResponse(
        {
            "sync_run_id": run.pk,
            "mode": run.mode,
            "status": run.status,
            "created": run.created_count,
            "updated": run.updated_count,
            "unchanged": run.unchanged_count,
            "rejected": run.rejected_count,
            "idempotency_key": run.idempotency_key,
        },
        status=200,
    )
