import csv
import json
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model, login as auth_login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, connection
from django.db.models import Count, F, Q, Sum
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from datetime import datetime

from .accounts import (
    bootstrap_initial_admin,
    change_user_role,
    create_workspace_user,
    has_any_users,
    is_workspace_admin,
    reset_user_password,
    toggle_user_active,
)
from .analytics import (
    capacity_sensitivity,
    explain_day_plan,
    historical_effort_calibration,
    simulate_plan_risk,
)
from .cluster import MINIMUM_POSTGRESQL, classify_database_error, is_supported_pg_version, local_pg187_status
from .day_planning import OPTIMIZED, day_plans, snapshot_cases
from .decision import POLICY_LABELS, CaseInput, case_sla_status
from .forms import (
    AdminPasswordResetForm,
    BacklogForm,
    CreateUserForm,
    DayCapacityForm,
    ImportForm,
    InitialSetupForm,
    PublishQueueForm,
    ReplanForm,
    SimulationForm,
    WorkItemForm,
)
from .ingestion import ImportError, import_csv
from .middleware import (
    REMOTE_COOKIE_NAME,
    REMOTE_SESSION_MAX_AGE,
    get_active_remote_credential_record,
    get_runtime_remote_state,
    is_remote_request,
    issue_remote_session_cookie_value,
)
from .models import AuditEvent, Case, ImportBatch, Resource, SimulationComparison, WorkItem, WorkItemLog, WorkQueue
from .planning_forms import WorkItemLogForm, WorkItemReassignForm
from .remote_access import verify_remote_credential
from .replanning import preview_replan, queue_window
from .simulation import compare_backlog
from .work_queue import (
    ACTIVE,
    QueueConflict,
    add_work_item_log,
    approve_work_queue,
    publish_day,
    publish_optimized,
    queue_execution_analytics,
    reassign_work_item,
    update_item,
    workspace_execution_kpis,
)

PAGE_SIZE = 25
CASE_FIELDS = ("id", "external_id", "category", "created_at", "due_at", "impact", "estimated_effort_minutes", "status")
BATCH_FIELDS = ("id", "source_name", "imported_at", "valid_count", "rejected_count")
METRIC_LABELS = {
    "processed": "Cases processed", "sla_met_pct": "SLA met (%)", "late_completed": "Completed late",
    "open_overdue": "Overdue at close", "delay_minutes": "Total delay (min)", "processed_impact": "Impact processed",
    "utilization_pct": "Capacity used (%)", "mean_wait_minutes": "Mean wait (min)", "p95_wait_minutes": "P95 wait (min)",
    "ineligible": "Over daily capacity", "pending": "Pending at close", "long_pending_eligible": "Long eligible cases pending",
}
QUEUE_EVENT_LABELS = {
    "publish_queue": "Published queue", "publish_resource_plan": "Published resource plan",
    "approve_queue": "Approved queue",
    "claim_work_item": "Took case", "release_work_item": "Returned case",
    "complete_work_item": "Completed case", "defer_work_item": "Deferred case",
    "reassign_work_item": "Reassigned case",
    "log_comment": "Comment added", "log_incident": "Incident reported",
}
QUEUE_VIEWS = {"all": "All cases", "available": "Available", "mine": "My work"}
WORK_ITEM_MESSAGES = {
    "claim": "Case assigned to you.", "release": "Case returned to the queue.",
    "complete": "Case completed.", "defer": "Case deferred.",
}


def api_access(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required."}, status=401)
        try:
            return view(request, *args, **kwargs)
        except Http404:
            return JsonResponse({"error": "Resource not found."}, status=404)
    return wrapped


def _page(query, request):
    return Paginator(query, PAGE_SIZE).get_page(request.GET.get("page", 1))


def _paginated(page, results):
    return JsonResponse({"count": page.paginator.count, "page": page.number,
                         "page_size": PAGE_SIZE, "results": list(results)})


def _backlog(form):
    cases = Case.objects.order_by("due_at", "external_id").select_related("assigned_resource", "profile")
    if filters := form.cleaned_data:
        if filters.get("status"):
            cases = cases.filter(status=filters["status"])
        if filters.get("category"):
            cases = cases.filter(category__iexact=filters["category"])
        if filters.get("priority"):
            cases = cases.filter(priority=filters["priority"])
        if filters.get("work_type"):
            cases = cases.filter(work_type__iexact=filters["work_type"].strip())
        if filters.get("skill"):
            skill_q = filters["skill"].strip().lower()
            matching_pks = [
                pk
                for pk, skills in cases.values_list("pk", "required_skills")
                if skill_q in [str(s).lower() for s in (skills or [])]
            ]
            cases = cases.filter(pk__in=matching_pks)
        if filters.get("due_before"):
            cases = cases.filter(due_at__date__lte=filters["due_before"])
    return cases


def _upload(request):
    form = ImportForm(request.POST, request.FILES)
    if form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            return form, import_csv(upload.read(), upload.name, request.user)
        except ImportError as error:
            form.add_error("file", str(error))
    return form, None


def _compare(form, actor):
    if form.is_valid():
        try:
            return compare_backlog(**form.cleaned_data, actor=actor)
        except ValueError as error:
            form.add_error(None, str(error))
    return None


def _get_comparison(pk):
    return get_object_or_404(SimulationComparison.objects.prefetch_related("runs__policy"), pk=pk)


def _get_run(comparison, key):
    return get_object_or_404(comparison.runs.select_related("policy"), policy__name=key)


def _items(comparison, items):
    for item in items:
        row = comparison.input_snapshot[item.external_id]
        case = CaseInput(
            item.external_id,
            row["category"],
            datetime.fromisoformat(row["created_at"]),
            datetime.fromisoformat(row["due_at"]),
            row["impact"],
            row["estimated_effort_minutes"],
        )
        sla_state, slack_minutes = case_sla_status(case, comparison.as_of)
        yield {"external_id": item.external_id, **row,
               "rank": item.rank, "score": item.score, "contributions": item.contributions,
               "sla_state": sla_state, "slack_minutes": slack_minutes,
               "selected": item.completed_at is not None, "day": item.day, "completed_at": item.completed_at}


@login_required
@require_GET
def backlog(request):
    form = BacklogForm(request.GET)
    form.is_valid()
    page = _page(_backlog(form), request)
    return render(request, "backlog.html", {"form": form, "page_obj": page, "now": timezone.now()})


@login_required
@require_http_methods(["GET", "POST"])
def imports(request):
    form = ImportForm()
    if request.method == "POST":
        form, batch = _upload(request)
        if batch:
            return redirect("import-detail", pk=batch.pk)
    page = _page(ImportBatch.objects.order_by("-pk"), request)
    return render(request, "imports.html", {"form": form, "page_obj": page})


@login_required
@require_GET
def import_detail(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    return render(request, "import_detail.html", {"batch": batch, "page_obj": _page(batch.rejections.all(), request)})


@login_required
@require_http_methods(["GET", "POST"])
def simulations(request):
    form = SimulationForm(initial={"as_of": timezone.now()})
    if request.method == "POST":
        form = SimulationForm(request.POST)
        comparison = _compare(form, request.user)
        if comparison:
            return redirect("simulation-detail", pk=comparison.pk)
    page = _page(SimulationComparison.objects.defer("input_snapshot").order_by("-pk"), request)
    return render(request, "simulations.html", {"form": form, "page_obj": page})


@login_required
@require_GET
def simulation_detail(request, pk):
    comparison = _get_comparison(pk)
    if request.GET.get("policy") in OPTIMIZED:
        return redirect(reverse("day-planning", args=[pk], query={
            "capacity": comparison.daily_capacity, "objective": request.GET["policy"],
        }))
    runs = [entry for entry in comparison.runs.all() if entry.policy.name not in OPTIMIZED]
    run = _get_run(comparison, request.GET.get("policy", "weighted"))
    page = _page(run.items.all(), request)
    metrics = [(label, *(execution.metrics.get(key) for execution in runs)) for key, label in METRIC_LABELS.items()]
    return render(request, "simulation_detail.html", {"comparison": comparison, "runs": runs, "run": run,
                  "policy_labels": POLICY_LABELS,
                  "metrics": metrics, "page_obj": page, "items": _items(comparison, page),
                  "published_queues": comparison.work_queues.select_related("policy").order_by("day")})


@login_required
@require_GET
def day_planning(request, pk):
    comparison = get_object_or_404(SimulationComparison, pk=pk)
    form = DayCapacityForm(request.GET if "capacity" in request.GET else None,
                           initial={"capacity": comparison.daily_capacity, "objective": "maximum-impact"})
    scenarios = []
    limit_message = ""
    objective = "maximum-impact"
    try:
        cases = snapshot_cases(comparison.input_snapshot)
        capacities = [comparison.daily_capacity]
        if form.is_bound and form.is_valid():
            objective = form.cleaned_data["objective"] or objective
            if form.cleaned_data["capacity"] != capacities[0]:
                capacities.append(form.cleaned_data["capacity"])
        for capacity in capacities:
            plans = day_plans(cases, comparison.as_of, capacity)
            objective_gain = plans[2].impact - plans[0].impact
            scenarios.append({"capacity": capacity, "plans": plans,
                              "gain": objective_gain,
                              "best_on_time": max(plans, key=lambda plan: plan.on_time),
                              "oversized": sum(case.effort > capacity for case in cases),
                              "shortfall": max(0, sum(case.effort for case in cases) - capacity)})
    except ValueError as error:
        limit_message = str(error)
    impact_max = max((plan.impact for scenario in scenarios for plan in scenario["plans"]), default=0) or 1
    on_time_max = max((plan.on_time for scenario in scenarios for plan in scenario["plans"]), default=0) or 1
    for scenario in scenarios:
        points = {}
        for number, plan in enumerate(scenario["plans"], start=1):
            point = (48 + 300 * plan.impact // impact_max, 162 - 130 * plan.on_time // on_time_max)
            points.setdefault(point, []).append(str(number))
        scenario["points"] = [{"x": x, "y": y, "labels": ", ".join(labels)} for (x, y), labels in points.items()]
    selected = next((plan for plan in scenarios[-1]["plans"] if plan.key == objective), None) if scenarios else None
    page = _page(selected.selected, request) if selected else None
    impact_change = scenarios[1]["plans"][2].impact - scenarios[0]["plans"][2].impact if len(scenarios) == 2 else None
    baseline_only = len(scenarios) == 1 and (not form.is_bound or not form.errors)
    explanation = None
    sensitivity = []
    risk = None
    if scenarios and selected:
        selected_cap = scenarios[-1]["capacity"]
        explanation = explain_day_plan(cases, selected, comparison.as_of, selected_cap)
        sensitivity = capacity_sensitivity(cases, comparison.as_of, selected_cap, objective)
        risk = simulate_plan_risk(selected, comparison.as_of, selected_cap,
                                  calibration=historical_effort_calibration())
    timeline = []
    for item in page or ():
        case = item.ranked.case
        finish = int((item.completed_at - comparison.as_of).total_seconds() / 60)
        capacity = scenarios[-1]["capacity"]
        timeline.append({"item": item, "start": (finish - case.effort) * 1000 // capacity,
                         "width": max(1, case.effort * 1000 // capacity),
                         "on_time": item.completed_at <= case.due_at,
                         "explanation": explanation["selected_notes"].get(case.external_id) if explanation else None})
    return render(request, "day_planning.html", {"comparison": comparison, "form": form,
                  "scenarios": scenarios, "selected_capacity": scenarios[-1]["capacity"] if scenarios else None,
                  "impact_change": impact_change,
                  "impact_max": impact_max, "on_time_max": on_time_max,
                  "selected": selected, "can_publish": baseline_only and selected and selected.selected,
                  "explanation": explanation, "sensitivity": sensitivity, "risk": risk,
                  "timeline": timeline,
                  "page_obj": page, "limit_message": limit_message})


@login_required
@require_GET
def import_template_csv(request):
    from operations.management.commands.bootstrap_web import SAMPLE_CSV

    response = HttpResponse(SAMPLE_CSV, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="decisionops-template.csv"'
    return response


@login_required
@require_POST
def import_sample_batch(request):
    from operations.management.commands.bootstrap_web import SAMPLE_CSV

    batch = import_csv(SAMPLE_CSV.encode("utf-8"), "sample-operational-backlog.csv")
    messages.success(request, f"Loaded sample backlog ({batch.valid_count} valid cases).")
    return redirect("import-detail", pk=batch.pk)


@login_required
@require_GET
def export_day_plan(request, pk):
    comparison = get_object_or_404(SimulationComparison.objects.only("id", "as_of", "daily_capacity", "input_snapshot"), pk=pk)
    objective = (request.GET.get("objective") or "maximum-impact").strip()
    cases = snapshot_cases(comparison.input_snapshot)
    plans = day_plans(cases, comparison.as_of, comparison.daily_capacity)
    selected = next((p for p in plans if p.key == objective), plans[2])
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="day-plan-{comparison.pk}-{selected.key}.csv"'
    writer = csv.writer(response)
    writer.writerow(["external_id", "category", "impact", "effort_minutes", "completed_at_utc", "on_time"])
    for item in selected.selected:
        case = item.ranked.case
        writer.writerow([
            case.external_id,
            case.category,
            case.impact,
            case.effort,
            item.completed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "yes" if item.completed_at <= case.due_at else "no",
        ])
    return response


@api_access
@require_GET
def api_day_plan_what_if(request, pk):
    comparison = get_object_or_404(SimulationComparison.objects.only("id", "as_of", "daily_capacity", "input_snapshot"), pk=pk)
    raw_cap = (request.GET.get("capacity") or "").strip()
    try:
        capacity = int(raw_cap) if raw_cap else comparison.daily_capacity
    except ValueError:
        return JsonResponse({"error": "Capacity must be a positive integer."}, status=400)
    if not 1 <= capacity <= 10_000:
        return JsonResponse({"error": "Capacity must be between 1 and 10000 minutes."}, status=400)
    try:
        cases = snapshot_cases(comparison.input_snapshot)
        plans = day_plans(cases, comparison.as_of, capacity)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "comparison_id": comparison.pk,
            "capacity": capacity,
            "gain_over_fifo": plans[2].impact - plans[0].impact,
            "shortfall": max(0, sum(case.effort for case in cases) - capacity),
            "plans": [
                {
                    "key": p.key,
                    "strategy": p.strategy,
                    "impact": p.impact,
                    "cases": len(p.selected),
                    "on_time": p.on_time,
                    "minutes": p.minutes,
                }
                for p in plans
            ],
        }
    )


@login_required
@require_POST
def apply_what_if_capacity(request, pk):
    """Integrate the What-If slider directly into the planning & publication flow."""
    source = get_object_or_404(SimulationComparison.objects.only("id", "as_of", "days", "daily_capacity"), pk=pk)
    raw_cap = (request.POST.get("capacity") or "").strip()
    objective = (request.POST.get("objective") or "maximum-impact").strip()
    try:
        capacity = int(raw_cap)
    except ValueError:
        messages.error(request, "Capacity must be an integer between 1 and 1,440 minutes.")
        return redirect("day-planning", pk=source.pk)
    if not 1 <= capacity <= 1440:
        messages.error(request, "Capacity must be an integer between 1 and 1,440 minutes.")
        return redirect("day-planning", pk=source.pk)
    try:
        new_comp = compare_backlog(as_of=source.as_of, days=source.days, capacity=capacity, actor=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("day-planning", pk=source.pk)
    messages.success(request, f"Created simulation #{new_comp.pk} at {capacity} min/day ready to review and publish.")
    return redirect(reverse("day-planning", args=[new_comp.pk]) + f"?objective={objective}")


@login_required
@require_POST
def publish_day_plan(request, pk):
    get_object_or_404(SimulationComparison.objects.only("id"), pk=pk)
    objective = request.POST.get("objective")
    back = reverse("day-planning", args=[pk])
    try:
        queue = publish_optimized(pk, objective, request.user)
    except ValueError as error:
        return _queue_error(request, str(error), back, 400)
    except QueueConflict as error:
        return _queue_error(request, str(error), back, 409)
    return redirect("work-queue", pk=queue.pk)


@login_required
@require_GET
def work_queues(request):
    queues = WorkQueue.objects.select_related("policy").annotate(
        total=Count("items"), completed=Count("items", filter=Q(items__status=WorkItem.Status.COMPLETED)),
    ).order_by("-pk")
    return render(
        request,
        "work_queues.html",
        {"page_obj": _page(queues, request), "kpis": workspace_execution_kpis()},
    )


@login_required
@require_GET
def export_work_queue_csv(request, pk):
    """Export planned vs actual execution audit log for a WorkQueue as CSV."""
    queue = get_object_or_404(WorkQueue.objects.select_related("policy"), pk=pk)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="work-queue-{queue.pk}-execution.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "external_id",
        "status",
        "assigned_resource",
        "operator",
        "planned_minutes",
        "actual_minutes",
        "planned_due_at_utc",
        "completed_at_utc",
        "sla_met",
        "breach_reason",
        "defer_reason",
        "reassignments",
    ])
    for item in queue.items.select_related("case", "assigned_resource", "assignee").order_by("plan__rank", "pk"):
        sla_met = ""
        if item.completed_at:
            sla_met = "yes" if item.completed_at <= item.planned_due_at else "no"
        writer.writerow([
            _csv_cell(item.case.external_id),
            item.status,
            _csv_cell(item.assigned_resource.code if item.assigned_resource_id else ""),
            _csv_cell(item.assignee.get_username() if item.assignee_id else ""),
            item.planned_minutes,
            item.actual_minutes if item.actual_minutes is not None else "",
            item.planned_due_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            item.completed_at.strftime("%Y-%m-%dT%H:%M:%SZ") if item.completed_at else "",
            sla_met,
            _csv_cell(item.breach_reason),
            _csv_cell(item.defer_reason),
            item.reassignment_count,
        ])
    return response


@login_required
@require_GET
def work_queue(request, pk):
    queue = get_object_or_404(WorkQueue.objects.select_related("policy", "approved_by"), pk=pk)
    items = queue.items.select_related("case", "assignee", "assigned_resource", "plan").order_by("plan__completed_at", "plan__rank", "pk")
    completed = Q(status=WorkItem.Status.COMPLETED)
    summary = items.aggregate(
        total=Count("pk"), completed=Count("pk", filter=completed),
        on_time=Count("pk", filter=completed & Q(completed_at__lte=F("planned_due_at"))),
        overdue=Count("pk", filter=Q(status__in=ACTIVE, planned_due_at__lt=timezone.now())),
        completed_planned=Sum("planned_minutes", filter=completed, default=0),
        actual=Sum("actual_minutes", default=0),
    )
    summary["late"] = summary["completed"] - summary["on_time"]
    summary["effort_delta"] = summary["actual"] - summary["completed_planned"]
    # Compare the same completed cases, regardless of the current filter or page.
    finished = list(items.filter(completed).values_list("pk", "completed_at"))
    actual_order = {pk: position for position, (pk, _) in
                    enumerate(sorted(finished, key=lambda row: (row[1], row[0])), start=1)}
    sequence = {pk: (position, actual_order[pk]) for position, (pk, _) in enumerate(finished, start=1)}
    summary["reordered"] = sum(planned != actual for planned, actual in sequence.values())
    queue_actions = {"publish_queue", "publish_resource_plan", "approve_queue"}
    events = list(AuditEvent.objects.filter(
        Q(action__in=queue_actions, entity_id=queue.pk)
        | Q(action__in=QUEUE_EVENT_LABELS.keys() - queue_actions, entity_id__in=queue.items.values("pk")),
    ).select_related("actor").order_by("-pk")[:25])
    cases = dict(queue.items.filter(pk__in=[event.entity_id for event in events if event.action not in queue_actions])
                 .values_list("pk", "case__external_id"))
    activity = [(event, QUEUE_EVENT_LABELS.get(event.action, event.action), cases.get(event.entity_id) if event.action not in queue_actions else None)
                for event in events]
    selected = request.GET.get("view", "all")
    if selected not in QUEUE_VIEWS:
        selected = "all"
    if selected == "available":
        items = items.filter(status=WorkItem.Status.QUEUED)
    elif selected == "mine":
        items = items.filter(status=WorkItem.Status.IN_PROGRESS, assignee=request.user)
    page = _page(items, request)
    for item in page:
        item.completion_order = sequence.get(item.pk)
    analytics = queue_execution_analytics(queue)
    recent_logs = list(
        WorkItemLog.objects.filter(work_item__queue=queue)
        .select_related("work_item__case", "author")
        .order_by("-created_at")[:20]
    )
    operators = list(get_user_model().objects.filter(is_active=True).order_by("username"))
    resources = list(Resource.objects.filter(is_active=True).order_by("code"))
    breach_choices = [(k, v) for k, v in WorkItem.BreachReason.choices if k]
    return render(request, "work_queue.html", {"queue": queue, "summary": summary, "analytics": analytics,
                                               "activity": activity, "recent_logs": recent_logs,
                                               "operators": operators, "resources": resources,
                                               "breach_choices": breach_choices,
                                               "queue_view": selected, "queue_views": QUEUE_VIEWS,
                                               "page_obj": page})


@login_required
@require_POST
def approve_queue_view(request, pk):
    queue = get_object_or_404(WorkQueue, pk=pk)
    approve_work_queue(queue, request.user, notes=request.POST.get("approval_notes", ""))
    messages.success(request, f"Queue {queue.pk} approved for execution.")
    return redirect("work-queue", pk=queue.pk)


@login_required
@require_POST
def work_item_reassign(request, pk):
    item = get_object_or_404(WorkItem, pk=pk)
    back = reverse("work-queue", args=[item.queue_id])
    form = WorkItemReassignForm(request.POST)
    if not form.is_valid():
        return _queue_error(request, "Invalid reassignment details.", back, 400)
    User = get_user_model()
    target_user = User.objects.filter(pk=form.cleaned_data["target_user_id"], is_active=True).first() if form.cleaned_data.get("target_user_id") else None
    target_res = Resource.objects.filter(pk=form.cleaned_data["target_resource_id"], is_active=True).first() if form.cleaned_data.get("target_resource_id") else None
    try:
        reassign_work_item(item, request.user, target_user=target_user, target_resource=target_res, reason=form.cleaned_data.get("reason", ""))
    except (QueueConflict, ValueError) as exc:
        return _queue_error(request, str(exc), back, 409 if isinstance(exc, QueueConflict) else 400)
    messages.success(request, "Case reassigned.")
    return redirect(back)


@login_required
@require_POST
def work_item_log(request, pk):
    item = get_object_or_404(WorkItem, pk=pk)
    back = reverse("work-queue", args=[item.queue_id])
    form = WorkItemLogForm(request.POST)
    if not form.is_valid():
        return _queue_error(request, "Enter a valid comment or incident description.", back, 400)
    try:
        add_work_item_log(item, request.user, **form.cleaned_data)
    except ValueError as exc:
        return _queue_error(request, str(exc), back, 400)
    messages.success(request, "Execution log entry recorded.")
    return redirect(back)


@login_required
@require_GET
def replan_queue(request, pk):
    queue = get_object_or_404(WorkQueue.objects.select_related("comparison", "policy"), pk=pk)
    start, end = queue_window(queue)
    default_resume = min(max(timezone.now(), start), end)
    form = ReplanForm(request.GET or None, initial={"resume": default_resume, "strategy": queue.policy.name})
    preview = None
    if form.is_valid():
        try:
            preview = preview_replan(queue, **form.cleaned_data)
        except ValueError as exc:
            form.add_error(None, str(exc))
    return render(request, "replan_queue.html", {
        "queue": queue, "window_start": start, "window_end": end, "form": form, "preview": preview,
    })


def _queue_error(request, message, return_url, status):
    return render(request, "queue_error.html", {"message": message, "return_url": return_url}, status=status)


@login_required
@require_POST
def publish_queue(request, pk):
    comparison = get_object_or_404(SimulationComparison.objects.only("id", "days"), pk=pk)
    back = reverse("simulation-detail", args=[pk])
    form = PublishQueueForm(request.POST)
    if not form.is_valid() or form.cleaned_data["day"] > comparison.days:
        return _queue_error(request, "Select a policy and a day within the simulation horizon.", back, 400)
    run = _get_run(comparison, form.cleaned_data["policy"])
    try:
        queue = publish_day(run, form.cleaned_data["day"], request.user)
    except QueueConflict as error:
        return _queue_error(request, str(error), back, 409)
    return redirect("work-queue", pk=queue.pk)


@login_required
@require_POST
def work_item_action(request, pk):
    item = get_object_or_404(WorkItem, pk=pk)
    selected = request.POST.get("view")
    query = {"view": selected} if selected in ("available", "mine") else {}
    page = request.POST.get("page", "")
    if 0 < len(page) <= 10 and page.isascii() and page.isdecimal() and int(page) > 1:
        query["page"] = int(page)
    back = reverse("work-queue", args=[item.queue_id], query=query)
    form = WorkItemForm(request.POST)
    if not form.is_valid():
        return _queue_error(request, " ".join(error for errors in form.errors.values() for error in errors), back, 400)
    try:
        update_item(item, request.user, **form.cleaned_data)
    except QueueConflict as error:
        return _queue_error(request, str(error), back, 409)
    messages.success(request, WORK_ITEM_MESSAGES[form.cleaned_data["action"]])
    return redirect(back)


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def _export(comparison, run):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="decisionops-{comparison.pk}-{run.policy.name}.csv"'
    columns = ("external_id", "category", "rank", "day", "estimated_effort_minutes", "impact", "due_at", "completed_at")
    writer = csv.writer(response)
    writer.writerow(columns)
    selected = run.items.filter(completed_at__isnull=False).order_by("day", "completed_at", "rank")
    for item in _items(comparison, selected.iterator()):
        writer.writerow(_csv_cell(item[column]) for column in columns)
    return response


@login_required
@require_GET
def export(request, pk):
    comparison = _get_comparison(pk)
    return _export(comparison, _get_run(comparison, request.GET.get("policy", "weighted")))


@api_access
@require_GET
def api_cases(request):
    form = BacklogForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    page = _page(_backlog(form).values(*CASE_FIELDS), request)
    return _paginated(page, page)


@api_access
@require_GET
def api_case(request, pk):
    return JsonResponse(get_object_or_404(Case.objects.values(*CASE_FIELDS), pk=pk))


@api_access
@require_http_methods(["GET", "POST"])
def api_imports(request):
    if request.method == "GET":
        page = _page(ImportBatch.objects.order_by("-pk").values(*BATCH_FIELDS), request)
        return _paginated(page, page)
    form, batch = _upload(request)
    if batch is None:
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    return JsonResponse({name: getattr(batch, name) for name in BATCH_FIELDS})


@api_access
@require_GET
def api_import(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    page = _page(batch.rejections.values("row_number", "error_code"), request)
    return JsonResponse({**{name: getattr(batch, name) for name in BATCH_FIELDS},
                         "rejections": list(page), "page": page.number, "page_size": PAGE_SIZE})


@api_access
@require_http_methods(["GET", "POST"])
def api_simulations(request):
    if request.method == "GET":
        page = _page(SimulationComparison.objects.order_by("-pk").values("id", "as_of", "daily_capacity", "days"), request)
        return _paginated(page, page)
    if request.content_type != "application/json":
        return JsonResponse({"error": "Expected application/json."}, status=415)
    try:
        data = json.loads(request.body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return JsonResponse({"error": "Expected a JSON object."}, status=400)
    if not isinstance(data.get("as_of"), str) or any(type(data.get(key)) is not int for key in ("capacity", "days")):
        return JsonResponse({"error": "Expected a timestamp and integer capacity and days."}, status=400)
    form = SimulationForm(data)
    comparison = _compare(form, request.user)
    if comparison is None:
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    return JsonResponse({"id": comparison.pk}, status=201,
                        headers={"Location": reverse("api-simulation", args=[comparison.pk])})


@api_access
@require_GET
def api_simulation(request, pk):
    comparison = _get_comparison(pk)
    return JsonResponse({"id": comparison.pk, "as_of": comparison.as_of, "capacity": comparison.daily_capacity,
                         "days": comparison.days, "input_count": len(comparison.input_snapshot), "runs": [
                             {"policy": run.policy.name, "version": run.policy.version, "weights": run.policy.weights,
                              "metrics": run.metrics, "daily_minutes": run.daily_minutes, "elapsed_ms": run.elapsed_ms}
                             for run in comparison.runs.all() if run.policy.name not in OPTIMIZED]})


@api_access
@require_GET
def api_results(request, pk):
    comparison = _get_comparison(pk)
    run = _get_run(comparison, request.GET.get("policy", "weighted"))
    page = _page(run.items.all(), request)
    return _paginated(page, _items(comparison, page))


@api_access
@require_GET
def api_export(request, pk):
    comparison = _get_comparison(pk)
    return _export(comparison, _get_run(comparison, request.GET.get("policy", "weighted")))


@api_access
@require_GET
def api_day_plan(request, pk):
    comparison = get_object_or_404(SimulationComparison, pk=pk)
    objective = request.GET.get("objective", "maximum-impact")
    if objective not in OPTIMIZED:
        return JsonResponse({"error": "Select a supported objective (maximum-impact or protect-deadlines)."}, status=400)
    raw_cap = request.GET.get("capacity")
    if raw_cap is None:
        capacity = comparison.daily_capacity
    else:
        try:
            capacity = int(raw_cap)
        except ValueError:
            return JsonResponse({"error": "Capacity must be an integer between 0 and 1,440."}, status=400)
    try:
        cases = snapshot_cases(comparison.input_snapshot)
        plans = day_plans(cases, comparison.as_of, capacity)
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    selected = next(p for p in plans if p.key == objective)
    explanation = explain_day_plan(cases, selected, comparison.as_of, capacity)
    sensitivity = capacity_sensitivity(cases, comparison.as_of, capacity, objective)
    risk = simulate_plan_risk(selected, comparison.as_of, capacity, calibration=historical_effort_calibration())
    return JsonResponse({
        "comparison_id": comparison.pk,
        "as_of": comparison.as_of,
        "capacity": capacity,
        "objective": objective,
        "plans": [
            {
                "key": p.key,
                "strategy": p.strategy,
                "impact": p.impact,
                "minutes": p.minutes,
                "on_time": p.on_time,
                "cases": len(p.selected),
            }
            for p in plans
        ],
        "selected": [
            {
                "external_id": item.ranked.case.external_id,
                "category": item.ranked.case.category,
                "impact": item.ranked.case.impact,
                "effort": item.ranked.case.effort,
                "completed_at": item.completed_at,
                "on_time": item.completed_at <= item.ranked.case.due_at,
                **explanation["selected_notes"][item.ranked.case.external_id],
            }
            for item in selected.selected
        ],
        "excluded_counterfactuals": explanation["excluded_notes"],
        "excluded_total": explanation["excluded_total"],
        "sensitivity": sensitivity,
        "risk": risk,
    })


@require_GET
def healthz(request):
    """Real database health probe (loopback returns detailed diagnostics, remote returns minimal status)."""
    remote = is_remote_request(request)
    try:
        with connection.cursor() as cur:
            if connection.vendor == "postgresql":
                major, patch = connection.get_database_version()
                cur.execute("SELECT current_database(), current_user")
                db_name, db_user = cur.fetchone()
                compatible = is_supported_pg_version((major, patch))
                if not compatible:
                    payload = {"status": "error"} if remote else {
                        "status": "incompatible_postgresql",
                        "vendor": "postgresql",
                        "version": f"{major}.{patch}",
                        "minimum_required": f"{MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}",
                    }
                    return JsonResponse(payload, status=503)
                if remote:
                    return JsonResponse({"status": "ok"})
                return JsonResponse({
                    "status": "ok",
                    "vendor": "postgresql",
                    "version": f"{major}.{patch}",
                    "database": db_name,
                    "user": db_user,
                    "host": connection.settings_dict.get("HOST", ""),
                    "port": str(connection.settings_dict.get("PORT", "")),
                    "remote": get_runtime_remote_state(),
                })
            cur.execute("SELECT 1")
            cur.fetchone()
            if remote:
                return JsonResponse({"status": "ok"})
            return JsonResponse({"status": "ok", "vendor": connection.vendor, "remote": get_runtime_remote_state()})
    except DatabaseError as exc:
        host = connection.settings_dict.get("HOST", "")
        port = connection.settings_dict.get("PORT", "")
        diagnosis = classify_database_error(exc, host=host, port=port)
        status_code = "starting_up" if (diagnosis["reason_code"] == "starting_up" and not remote) else "unavailable"
        payload = {"status": "unavailable"} if remote else {
            "status": status_code,
            "reason_code": diagnosis["reason_code"],
            "transient": diagnosis["transient"],
            "local_pg_state": diagnosis["local_pg_state"],
            "error": diagnosis["summary_en"],
            "hint": diagnosis["hint_en"],
        }
        return JsonResponse(payload, status=503)


@login_required
@require_GET
def system_status(request):
    """Read-only system and PostgreSQL 18.7+ diagnostics page (never exposes credentials)."""
    host = connection.settings_dict.get("HOST", "")
    port = str(connection.settings_dict.get("PORT", ""))
    local_pg = local_pg187_status(host, port or 5433) if host else {"installed": False, "state": "unknown"}
    db_info = {
        "vendor": connection.vendor,
        "host": host,
        "port": port,
        "database": connection.settings_dict.get("NAME", ""),
        "user": connection.settings_dict.get("USER", ""),
        "connected": False,
        "compatible_18_7": False,
        "version": "Unavailable",
        "version_full": "",
        "error": "",
        "diagnosis": None,
        "local_pg": local_pg,
    }
    try:
        with connection.cursor() as cur:
            if connection.vendor == "postgresql":
                major, patch = connection.get_database_version()
                cur.execute("SELECT version(), current_database(), current_user")
                version_full, current_db, current_usr = cur.fetchone()
                db_info.update({
                    "connected": True,
                    "compatible_18_7": is_supported_pg_version((major, patch)),
                    "version": f"PostgreSQL {major}.{patch}",
                    "version_full": version_full,
                    "database": current_db,
                    "user": current_usr,
                })
            else:
                cur.execute("SELECT 1")
                db_info.update({"connected": True, "version": connection.vendor})
    except DatabaseError as exc:
        diagnosis = classify_database_error(exc, host=host, port=port)
        db_info["diagnosis"] = diagnosis
        db_info["error"] = f"{diagnosis['label_en']}: {diagnosis['summary_en']} {diagnosis['hint_en']}"

    counts = {
        "cases": Case.objects.count() if db_info["connected"] else 0,
        "open_cases": Case.objects.filter(status=Case.Status.OPEN).count() if db_info["connected"] else 0,
        "imports": ImportBatch.objects.count() if db_info["connected"] else 0,
        "simulations": SimulationComparison.objects.count() if db_info["connected"] else 0,
        "queues": WorkQueue.objects.count() if db_info["connected"] else 0,
    }
    return render(request, "system_status.html", {
        "db": db_info,
        "counts": counts,
        "remote": get_runtime_remote_state(),
        "minimum_pg": f"{MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}",
    })


_AUTH_RATE_LOCK = __import__("threading").Lock()
_AUTH_ATTEMPTS: dict[str, list[float]] = {}
_AUTH_MAX_ATTEMPTS = 8
_AUTH_WINDOW_SECONDS = 300.0


def _auth_rate_key(request, scope: str) -> str:
    if is_remote_request(request):
        ip = (request.META.get("HTTP_CF_CONNECTING_IP") or request.META.get("REMOTE_ADDR") or "unknown").strip()
    else:
        ip = (request.META.get("REMOTE_ADDR") or "unknown").strip()
    return f"{scope}:{ip[:64]}"


def _auth_is_limited(key: str) -> bool:
    now = __import__("time").monotonic()
    with _AUTH_RATE_LOCK:
        recent = [ts for ts in _AUTH_ATTEMPTS.get(key, []) if now - ts < _AUTH_WINDOW_SECONDS]
        if recent:
            _AUTH_ATTEMPTS[key] = recent
        else:
            _AUTH_ATTEMPTS.pop(key, None)
        return len(recent) >= _AUTH_MAX_ATTEMPTS


def _auth_record_failure(key: str) -> None:
    now = __import__("time").monotonic()
    with _AUTH_RATE_LOCK:
        if len(_AUTH_ATTEMPTS) >= 1024:
            stale = [k for k, v in _AUTH_ATTEMPTS.items() if not v or now - v[-1] >= _AUTH_WINDOW_SECONDS]
            for k in stale:
                _AUTH_ATTEMPTS.pop(k, None)
            while len(_AUTH_ATTEMPTS) >= 1024:
                _AUTH_ATTEMPTS.pop(next(iter(_AUTH_ATTEMPTS)))
        recent = [ts for ts in _AUTH_ATTEMPTS.get(key, []) if now - ts < _AUTH_WINDOW_SECONDS]
        recent.append(now)
        _AUTH_ATTEMPTS[key] = recent


def _auth_clear_failures(key: str) -> None:
    with _AUTH_RATE_LOCK:
        _AUTH_ATTEMPTS.pop(key, None)


@require_http_methods(["GET", "POST"])
def remote_auth(request):
    """Verify DecisionOps 256-bit remote access credential before exposing operator login over Cloudflare."""
    next_url = request.POST.get("next") or request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        next_url = "/"
    error = ""
    status_code = 200
    if request.method == "POST":
        rate_key = _auth_rate_key(request, "remote_auth")
        if _auth_is_limited(rate_key):
            return render(
                request,
                "remote_auth.html",
                {"next": next_url, "error": "Too many failed attempts. Wait 5 minutes and try again."},
                status=429,
            )
        candidate = (request.POST.get("credential") or "").strip()
        record = get_active_remote_credential_record()
        if verify_remote_credential(candidate, record):
            _auth_clear_failures(rate_key)
            response = HttpResponseRedirect(next_url)
            response.set_cookie(
                REMOTE_COOKIE_NAME,
                issue_remote_session_cookie_value(str(record["hash_hex"])),
                max_age=REMOTE_SESSION_MAX_AGE,
                httponly=True,
                secure=request.is_secure(),
                samesite="Strict",
            )
            return response
        _auth_record_failure(rate_key)
        error = "Invalid remote access credential."
    return render(request, "remote_auth.html", {"next": next_url, "error": error}, status=status_code)


@require_POST
def remote_auth_logout(request):
    """Clear the remote access session cookie."""
    response = HttpResponseRedirect(reverse("remote-auth"))
    response.delete_cookie(REMOTE_COOKIE_NAME)
    return response


_LOGIN_ATTEMPTS: dict[str, list[float]] = {}
_LOGIN_MAX_ATTEMPTS = 10
_LOGIN_WINDOW_SECONDS = 300.0


def _login_client_key(request) -> str:
    ip = (
        request.META.get("HTTP_CF_CONNECTING_IP")
        if is_remote_request(request)
        else None
    ) or request.META.get("REMOTE_ADDR") or "unknown"
    return str(ip).strip()[:64]


def _login_is_limited(key: str) -> bool:
    import time

    now_ts = time.monotonic()
    recent = [ts for ts in _LOGIN_ATTEMPTS.get(key, []) if now_ts - ts < _LOGIN_WINDOW_SECONDS]
    if recent:
        _LOGIN_ATTEMPTS[key] = recent
    else:
        _LOGIN_ATTEMPTS.pop(key, None)
    return len(recent) >= _LOGIN_MAX_ATTEMPTS


def _record_login_failure(key: str) -> None:
    import time

    now_ts = time.monotonic()
    if len(_LOGIN_ATTEMPTS) >= 1024:
        stale = [k for k, v in _LOGIN_ATTEMPTS.items() if not v or now_ts - v[-1] >= _LOGIN_WINDOW_SECONDS]
        for k in stale:
            _LOGIN_ATTEMPTS.pop(k, None)
        while len(_LOGIN_ATTEMPTS) >= 1024:
            _LOGIN_ATTEMPTS.pop(next(iter(_LOGIN_ATTEMPTS)))
    recent = [ts for ts in _LOGIN_ATTEMPTS.get(key, []) if now_ts - ts < _LOGIN_WINDOW_SECONDS]
    recent.append(now_ts)
    _LOGIN_ATTEMPTS[key] = recent


@require_POST
def demo_login(request):
    from django.conf import settings

    if not getattr(settings, "DECISIONOPS_DEMO_MODE", False):
        return HttpResponse("Demo access is disabled.", status=403)
    user_model = get_user_model()
    user, created = user_model.objects.get_or_create(
        username="demo_operator",
        defaults={"is_active": True, "is_staff": False, "is_superuser": False},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    auth_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("backlog")


class WorkspaceLoginView(LoginView):
    """Standard operator login that redirects to first-run admin setup when no users exist yet."""

    def dispatch(self, request, *args, **kwargs):
        from django.conf import settings

        if not request.user.is_authenticated and not has_any_users():
            if getattr(settings, "DECISIONOPS_DEMO_MODE", False):
                user_model = get_user_model()
                u, created = user_model.objects.get_or_create(
                    username="demo_operator",
                    defaults={"is_active": True, "is_staff": False, "is_superuser": False},
                )
                if created:
                    u.set_unusable_password()
                    u.save(update_fields=["password"])
            else:
                return redirect("initial-setup")
        if request.method == "POST" and _login_is_limited(_login_client_key(request)):
            return HttpResponse("Too many failed login attempts. Wait 5 minutes and try again.", status=429)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        from django.conf import settings

        ctx = super().get_context_data(**kwargs)
        ctx["demo_mode"] = bool(getattr(settings, "DECISIONOPS_DEMO_MODE", False))
        return ctx

    def form_invalid(self, form):
        _record_login_failure(_login_client_key(self.request))
        return super().form_invalid(form)

    def form_valid(self, form):
        _LOGIN_ATTEMPTS.pop(_login_client_key(self.request), None)
        response = super().form_valid(form)
        from .ui_prefs import get_ui_preferences, save_ui_preferences

        uname = self.request.user.get_username()
        prefs = get_ui_preferences(username=uname)
        save_ui_preferences(
            language=str(prefs["language"]),
            theme=str(prefs["theme_disk"]),
            username=uname,
        )
        response.set_cookie(
            "decisionops_lang",
            str(prefs["language"]),
            max_age=31536000,
            path="/",
            samesite="Lax",
        )
        return response


@require_http_methods(["GET", "POST"])
def initial_setup(request):
    """One-time first-run wizard to create the initial Administrator when the workspace has no users."""
    if has_any_users():
        return redirect("backlog" if request.user.is_authenticated else "login")

    form = InitialSetupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            admin_user = bootstrap_initial_admin(
                username=form.cleaned_data["username"],
                password=form.cleaned_data["password"],
                email=form.cleaned_data["email"],
                full_name=form.cleaned_data["full_name"],
            )
        except ValidationError as exc:
            form.add_error("password", exc)
        except ValueError:
            messages.info(request, "Initial setup was already completed. Please sign in.")
            return redirect("login")
        else:
            auth_login(request, admin_user)
            messages.success(request, f"Administrator account '{admin_user.username}' created. Welcome to DecisionOps.")
            return redirect("backlog")
    return render(request, "setup.html", {"form": form})


ACCOUNT_EVENT_LABELS = {
    "bootstrap_admin": "Initialized administrator",
    "create_user": "Created user",
    "toggle_user_active": "Changed account status",
    "change_user_role": "Updated user role",
    "reset_user_password": "Reset user password",
    "change_own_password": "Changed own password",
}


@login_required
@require_http_methods(["GET", "POST"])
def user_management(request):
    """Administrator-only RBAC console to create and manage workspace accounts."""
    if not is_workspace_admin(request.user):
        raise PermissionDenied("Administrator privileges are required to manage users.")

    form = CreateUserForm()
    if request.method == "POST":
        form = CreateUserForm(request.POST)
        if form.is_valid():
            try:
                created = create_workspace_user(
                    request.user,
                    username=form.cleaned_data["username"],
                    password=form.cleaned_data["password"],
                    role=form.cleaned_data["role"],
                    email=form.cleaned_data["email"],
                    full_name=form.cleaned_data["full_name"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, f"Account '{created.username}' created successfully.")
                return redirect("user-management")

    User = get_user_model()
    users = list(User.objects.order_by("-is_staff", "-is_superuser", "username"))
    events = list(
        AuditEvent.objects.filter(action__in=ACCOUNT_EVENT_LABELS.keys())
        .select_related("actor")
        .order_by("-pk")[:20]
    )
    target_names = dict(User.objects.filter(pk__in=[e.entity_id for e in events]).values_list("pk", "username"))
    activity = [(e, ACCOUNT_EVENT_LABELS[e.action], target_names.get(e.entity_id, f"#{e.entity_id}")) for e in events]
    return render(request, "users.html", {"form": form, "users": users, "activity": activity})


@login_required
@require_POST
def user_action(request, pk):
    """Administrator-only POST actions for activating/deactivating, role updates, and password resets."""
    if not is_workspace_admin(request.user):
        raise PermissionDenied("Administrator privileges are required to manage users.")

    User = get_user_model()
    target = get_object_or_404(User, pk=pk)
    action = (request.POST.get("action") or "").strip()

    try:
        if action == "toggle_active":
            updated = toggle_user_active(request.user, target)
            state = "activated" if updated.is_active else "deactivated"
            messages.success(request, f"Account '{updated.username}' {state}.")
        elif action in {"make_admin", "make_operator"}:
            role = "admin" if action == "make_admin" else "operator"
            updated = change_user_role(request.user, target, role)
            label = "Administrator" if role == "admin" else "Operator"
            messages.success(request, f"Account '{updated.username}' updated to {label}.")
        elif action == "reset_password":
            reset_form = AdminPasswordResetForm(request.POST)
            if not reset_form.is_valid():
                err = " ".join(msg for errs in reset_form.errors.values() for msg in errs)
                messages.error(request, err or "Invalid password reset input.")
            else:
                reset_user_password(request.user, target, reset_form.cleaned_data["new_password"])
                messages.success(request, f"Password updated for '{target.username}'.")
        else:
            messages.error(request, "Unsupported user management action.")
    except (ValueError, ValidationError) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
    return redirect("user-management")


@login_required
@require_http_methods(["GET", "POST"])
def account_security(request):
    """Self-service account profile and password change for any authenticated user."""
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        updated_user = form.save()
        update_session_auth_hash(request, updated_user)
        AuditEvent.objects.create(actor=request.user, action="change_own_password", entity_id=request.user.pk)
        messages.success(request, "Your password has been updated.")
        return redirect("account-security")
    return render(request, "account.html", {
        "form": form,
        "is_admin": is_workspace_admin(request.user),
    })


@require_http_methods(["GET", "POST"])
def api_ui_preferences(request):
    """Read or persist local & per-user language/theme preferences shared with the desktop launcher."""
    from .ui_prefs import VALID_LANGUAGES, get_ui_preferences, save_ui_preferences

    username = ""
    try:
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            username = request.user.get_username()
    except Exception:
        username = ""

    if request.method == "GET":
        prefs = get_ui_preferences(username=username)
        return JsonResponse({
            "language": prefs["language"],
            "theme": prefs["theme"],
            "theme_disk": prefs["theme_disk"],
            "persisted": prefs["persisted"],
            "user": username,
        })

    try:
        payload = json.loads((request.body or b"{}").decode("utf-8"))
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Expected a JSON object.", "code": "invalid_json"}, status=400)
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"error": "Expected a JSON object.", "code": "invalid_json"}, status=400)

    lang = payload.get("language")
    theme = payload.get("theme")
    if lang is not None and str(lang).strip().lower() not in VALID_LANGUAGES:
        return JsonResponse({"error": "Unsupported language.", "code": "invalid_language"}, status=400)

    if not username and is_remote_request(request):
        return JsonResponse({"error": "Authentication required.", "code": "auth_required"}, status=401)

    saved = save_ui_preferences(language=lang, theme=theme, username=username)
    response = JsonResponse({
        "language": saved["language"],
        "theme": saved["theme"],
        "theme_disk": saved["theme_disk"],
        "persisted": True,
        "user": username,
    })
    response.set_cookie(
        "decisionops_lang",
        str(saved["language"]),
        max_age=31536000,
        path="/",
        samesite="Lax",
    )
    return response
