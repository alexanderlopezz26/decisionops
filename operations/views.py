import csv
import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .forms import BacklogForm, ImportForm, PublishQueueForm, SimulationForm, WorkItemForm
from .ingestion import MAX_BYTES, ImportError, import_csv
from .models import AuditEvent, Case, ImportBatch, SimulationComparison, WorkItem, WorkQueue
from .simulation import compare_backlog
from .work_queue import QueueConflict, publish_day, update_item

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
    "publish_queue": "Published queue", "claim_work_item": "Took case", "release_work_item": "Returned case",
    "complete_work_item": "Completed case", "defer_work_item": "Deferred case",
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
    cases = Case.objects.order_by("due_at", "external_id")
    if filters := form.cleaned_data:
        if filters.get("status"):
            cases = cases.filter(status=filters["status"])
        if filters.get("category"):
            cases = cases.filter(category__iexact=filters["category"])
        if filters.get("due_before"):
            cases = cases.filter(due_at__date__lte=filters["due_before"])
    return cases


def _upload(request):
    content_length = request.META.get("CONTENT_LENGTH", "")
    if content_length.isascii() and content_length.isdecimal() and (
        len(content_length) > 9 or int(content_length) > MAX_BYTES + 65_536
    ):
        form = ImportForm({})
        form.add_error("file", "CSV exceeds the 2 MiB limit.")
        return form, None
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
        yield {"external_id": item.external_id, **comparison.input_snapshot[item.external_id],
               "rank": item.rank, "score": item.score, "contributions": item.contributions,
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
    runs = list(comparison.runs.all())
    run = _get_run(comparison, request.GET.get("policy", "weighted"))
    page = _page(run.items.all(), request)
    metrics = [(label, *(execution.metrics.get(key) for execution in runs)) for key, label in METRIC_LABELS.items()]
    return render(request, "simulation_detail.html", {"comparison": comparison, "runs": runs, "run": run,
                  "metrics": metrics, "page_obj": page, "items": _items(comparison, page),
                  "published_queues": comparison.work_queues.select_related("policy").order_by("day")})


@login_required
@require_GET
def work_queues(request):
    queues = WorkQueue.objects.select_related("policy").annotate(
        total=Count("items"), completed=Count("items", filter=Q(items__status=WorkItem.Status.COMPLETED)),
    ).order_by("-pk")
    return render(request, "work_queues.html", {"page_obj": _page(queues, request)})


@login_required
@require_GET
def work_queue(request, pk):
    queue = get_object_or_404(WorkQueue.objects.select_related("policy"), pk=pk)
    items = queue.items.select_related("case", "assignee", "plan").order_by("plan__completed_at", "plan__rank", "pk")
    completed = Q(status=WorkItem.Status.COMPLETED)
    summary = items.aggregate(
        total=Count("pk"), completed=Count("pk", filter=completed),
        on_time=Count("pk", filter=completed & Q(completed_at__lte=F("planned_due_at"))),
        completed_planned=Sum("planned_minutes", filter=completed, default=0),
        actual=Sum("actual_minutes", default=0),
    )
    events = list(AuditEvent.objects.filter(
        Q(action="publish_queue", entity_id=queue.pk)
        | Q(action__in=QUEUE_EVENT_LABELS.keys() - {"publish_queue"}, entity_id__in=queue.items.values("pk")),
    ).select_related("actor").order_by("-pk")[:20])
    cases = dict(queue.items.filter(pk__in=[event.entity_id for event in events if event.action != "publish_queue"])
                 .values_list("pk", "case__external_id"))
    activity = [(event, QUEUE_EVENT_LABELS[event.action], cases.get(event.entity_id) if event.action != "publish_queue" else None)
                for event in events]
    return render(request, "work_queue.html", {"queue": queue, "summary": summary, "activity": activity,
                                               "page_obj": _page(items, request)})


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
    back = reverse("work-queue", args=[item.queue_id])
    form = WorkItemForm(request.POST)
    if not form.is_valid():
        return _queue_error(request, " ".join(error for errors in form.errors.values() for error in errors), back, 400)
    try:
        update_item(item, request.user, **form.cleaned_data)
    except QueueConflict as error:
        return _queue_error(request, str(error), back, 409)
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
                             for run in comparison.runs.all()]})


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
