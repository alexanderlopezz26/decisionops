from decimal import Decimal

from django.conf import settings
from django.db import models


class PlanningProfile(models.Model):
    class Domain(models.TextChoices):
        ITSM = "itsm", "ITSM / Incident Operations"
        FIELD_SERVICE = "field_service", "Field Service Dispatch"
        BACKOFFICE = "backoffice", "Back-Office Claims & Verifications"
        CUSTOM = "custom", "Custom Operations"

    slug = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=120)
    domain = models.CharField(max_length=24, choices=Domain.choices, default=Domain.ITSM)
    description = models.TextField(blank=True, default="")
    schema_config = models.JSONField(default=dict)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_default", "name"]

    def __str__(self) -> str:
        return self.name


class Team(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    max_parallel_cases = models.PositiveSmallIntegerField(default=10)
    calendar_config = models.JSONField(default=dict)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"


class Resource(models.Model):
    class Shift(models.TextChoices):
        DAY = "day", "Day"
        SWING = "swing", "Swing"
        NIGHT = "night", "Night"
        FLEXIBLE = "flexible", "Flexible"

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    team = models.ForeignKey(Team, on_delete=models.SET_NULL, null=True, blank=True, related_name="resources")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="planning_resources"
    )
    shift_name = models.CharField(max_length=16, choices=Shift.choices, default=Shift.DAY)
    shift_start_minute = models.PositiveSmallIntegerField(default=0)
    shift_end_minute = models.PositiveSmallIntegerField(default=480)
    daily_capacity_minutes = models.PositiveSmallIntegerField(default=480)
    max_load_pct = models.PositiveSmallIntegerField(default=100)
    skills = models.JSONField(default=list)
    hourly_cost = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("50.00"))
    availability = models.JSONField(default=dict)
    assignment_constraints = models.JSONField(default=dict)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(condition=models.Q(shift_end_minute__gt=models.F("shift_start_minute")), name="resource_valid_shift"),
            models.CheckConstraint(condition=models.Q(shift_end_minute__lte=1440), name="resource_shift_within_day"),
            models.CheckConstraint(condition=models.Q(daily_capacity_minutes__lte=1440), name="resource_valid_capacity"),
            models.CheckConstraint(condition=models.Q(max_load_pct__gte=1, max_load_pct__lte=100), name="resource_valid_max_load"),
            models.CheckConstraint(condition=models.Q(hourly_cost__gte=0), name="resource_non_negative_cost"),
        ]

    def __str__(self) -> str:
        return f"{self.code} — {self.name}"


class ImportBatch(models.Model):
    checksum = models.CharField(max_length=64, unique=True)
    source_name = models.CharField(max_length=200)
    imported_at = models.DateTimeField(auto_now_add=True)
    valid_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)


class Case(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    class Priority(models.TextChoices):
        CRITICAL = "critical", "Critical"
        HIGH = "high", "High"
        MEDIUM = "medium", "Medium"
        LOW = "low", "Low"

    external_id = models.CharField(max_length=80, unique=True)
    category = models.CharField(max_length=60)
    created_at = models.DateTimeField()
    due_at = models.DateTimeField()
    impact = models.PositiveSmallIntegerField()
    estimated_effort_minutes = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices)
    source_batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)
    profile = models.ForeignKey(PlanningProfile, on_delete=models.SET_NULL, null=True, blank=True, related_name="cases")
    work_type = models.CharField(max_length=40, default="incident")
    priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.MEDIUM)
    sla_target_minutes = models.PositiveIntegerField(null=True, blank=True)
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    required_skills = models.JSONField(default=list)
    dependencies = models.JSONField(default=list)
    constraints = models.JSONField(default=dict)
    assigned_resource = models.ForeignKey(Resource, on_delete=models.SET_NULL, null=True, blank=True, related_name="cases")
    custom_fields = models.JSONField(default=dict)

    class Meta:
        indexes = [
            models.Index(fields=["status", "due_at", "external_id"]),
            models.Index(fields=["work_type", "priority"], name="case_worktype_priority_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(impact__lte=100), name="case_impact_pct"),
            models.CheckConstraint(condition=models.Q(estimated_effort_minutes__gt=0), name="case_positive_effort"),
            models.CheckConstraint(condition=models.Q(due_at__gte=models.F("created_at")), name="case_valid_dates"),
            models.CheckConstraint(condition=models.Q(status__in=["open", "closed"]), name="case_valid_status"),
            models.CheckConstraint(condition=models.Q(cost__gte=0), name="case_non_negative_cost"),
        ]


class RejectedRecord(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="rejections")
    row_number = models.PositiveIntegerField()
    error_code = models.CharField(max_length=40)

    class Meta:
        ordering = ["row_number"]
        constraints = [models.UniqueConstraint(fields=["batch", "row_number"], name="one_rejection_per_row")]


class AuditEvent(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=40)
    entity_id = models.PositiveBigIntegerField()
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["action", "entity_id", "-id"], name="audit_action_entity_idx"),
        ]


class PolicyVersion(models.Model):
    name = models.CharField(max_length=30)
    version = models.PositiveSmallIntegerField()
    weights = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["name", "version"], name="unique_policy_version")]


class SimulationComparison(models.Model):
    as_of = models.DateTimeField()
    daily_capacity = models.PositiveSmallIntegerField()
    days = models.PositiveSmallIntegerField()
    input_snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class SimulationRun(models.Model):
    comparison = models.ForeignKey(SimulationComparison, on_delete=models.CASCADE, related_name="runs")
    policy = models.ForeignKey(PolicyVersion, on_delete=models.PROTECT)
    daily_minutes = models.JSONField(default=list)
    metrics = models.JSONField(default=dict)
    elapsed_ms = models.FloatField()

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["comparison", "policy"], name="one_run_per_policy")]


class SimulationItem(models.Model):
    run = models.ForeignKey(SimulationRun, on_delete=models.CASCADE, related_name="items")
    external_id = models.CharField(max_length=80)
    rank = models.PositiveIntegerField()
    score = models.FloatField(null=True)
    contributions = models.JSONField(default=dict)
    day = models.PositiveSmallIntegerField(null=True)
    completed_at = models.DateTimeField(null=True, db_index=True)

    class Meta:
        ordering = ["rank"]
        constraints = [models.UniqueConstraint(fields=["run", "rank"], name="one_item_per_rank")]


class WorkQueue(models.Model):
    class ApprovalStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        IN_EXECUTION = "in_execution", "In execution"
        CLOSED = "closed", "Closed"

    comparison = models.ForeignKey(SimulationComparison, on_delete=models.PROTECT, related_name="work_queues")
    policy = models.ForeignKey(PolicyVersion, on_delete=models.PROTECT)
    day = models.PositiveSmallIntegerField()
    excluded_count = models.PositiveIntegerField(default=0)
    published_at = models.DateTimeField(auto_now_add=True)
    approval_status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.APPROVED)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_queues"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.CharField(max_length=300, blank=True, default="")
    plan_snapshot = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["comparison", "day"], name="one_queue_per_comparison_day")]


class WorkItem(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Available"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        DEFERRED = "deferred", "Deferred"

    class BreachReason(models.TextChoices):
        NONE = "", "None"
        UNDERESTIMATED = "underestimated_effort", "Underestimated effort"
        UNAVAILABLE = "resource_unavailability", "Resource unavailability"
        DEPENDENCY = "upstream_dependency", "Upstream dependency delay"
        PREEMPTION = "priority_preemption", "Higher-priority preemption"
        SCOPE = "scope_creep", "Scope expansion"
        EXTERNAL = "external_blocker", "External blocker"
        OTHER = "other", "Other"

    queue = models.ForeignKey(WorkQueue, on_delete=models.PROTECT, related_name="items")
    plan = models.OneToOneField(SimulationItem, on_delete=models.PROTECT)
    case = models.ForeignKey(Case, on_delete=models.PROTECT)
    planned_minutes = models.PositiveIntegerField()
    planned_due_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    actual_minutes = models.PositiveIntegerField(null=True)
    completed_at = models.DateTimeField(null=True)
    defer_reason = models.CharField(max_length=240, blank=True)
    assigned_resource = models.ForeignKey(Resource, on_delete=models.SET_NULL, null=True, blank=True, related_name="work_items")
    planned_start_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    breach_reason = models.CharField(max_length=32, choices=BreachReason.choices, blank=True, default="")
    reassignment_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case"], condition=models.Q(status__in=["queued", "in_progress"]),
                                    name="one_active_work_item_per_case"),
            models.CheckConstraint(condition=(
                models.Q(status="queued", assignee__isnull=True, actual_minutes__isnull=True, completed_at__isnull=True, defer_reason="")
                | models.Q(status="in_progress", assignee__isnull=False, actual_minutes__isnull=True, completed_at__isnull=True, defer_reason="")
                | models.Q(status="completed", assignee__isnull=False, actual_minutes__isnull=False,
                           actual_minutes__range=(1, 100_000), completed_at__isnull=False, defer_reason="")
                | (models.Q(status="deferred", actual_minutes__isnull=True, completed_at__isnull=True) & ~models.Q(defer_reason=""))
            ), name="work_item_valid_state"),
        ]


class WorkItemLog(models.Model):
    class EntryType(models.TextChoices):
        COMMENT = "comment", "Comment"
        INCIDENT = "incident", "Incident"
        REASSIGNMENT = "reassignment", "Reassignment"
        DEVIATION = "deviation", "Deviation"
        STATUS_CHANGE = "status_change", "Status change"

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        CRITICAL = "critical", "Critical"

    work_item = models.ForeignKey(WorkItem, on_delete=models.CASCADE, related_name="logs")
    entry_type = models.CharField(max_length=24, choices=EntryType.choices, default=EntryType.COMMENT)
    severity = models.CharField(max_length=16, choices=Severity.choices, default=Severity.INFO)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    message = models.TextField()
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["work_item", "-created_at"], name="workitemlog_item_created_idx")]


class ColumnMappingPreset(models.Model):
    class FileFormat(models.TextChoices):
        CSV = "csv", "CSV"
        XLSX = "xlsx", "Excel (.xlsx)"

    name = models.CharField(max_length=120, unique=True)
    profile = models.ForeignKey(PlanningProfile, on_delete=models.SET_NULL, null=True, blank=True)
    file_format = models.CharField(max_length=12, choices=FileFormat.choices, default=FileFormat.CSV)
    column_map = models.JSONField(default=dict)
    defaults = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class ConnectorConfig(models.Model):
    class ConnectorType(models.TextChoices):
        CSV_EXCEL = "csv_excel", "CSV / Excel"
        REST_API = "rest_api", "Generic REST API"
        WEBHOOK = "webhook", "Inbound Webhook"
        SERVICENOW = "servicenow", "ServiceNow"
        JIRA = "jira", "Jira"

    class AuthMode(models.TextChoices):
        NONE = "none", "None"
        BEARER_ENV = "bearer_env", "Bearer Token (env var)"
        BASIC_ENV = "basic_env", "Basic Auth (env var)"
        API_KEY_ENV = "api_key_env", "API Key Header (env var)"
        HMAC_WEBHOOK = "hmac_webhook", "HMAC-SHA256 Webhook (env var)"

    class SyncMode(models.TextChoices):
        READ_ONLY = "read_only", "Read-only import"
        SIMULATION = "simulation", "Simulation (dry-run)"
        WRITE_ENABLED = "write_enabled", "Write-back enabled (explicit opt-in)"

    name = models.CharField(max_length=120, unique=True)
    connector_type = models.CharField(max_length=24, choices=ConnectorType.choices)
    profile = models.ForeignKey(PlanningProfile, on_delete=models.SET_NULL, null=True, blank=True)
    base_url = models.CharField(max_length=300, blank=True, default="")
    auth_mode = models.CharField(max_length=24, choices=AuthMode.choices, default=AuthMode.NONE)
    auth_secret_ref = models.CharField(max_length=120, blank=True, default="")
    field_mapping = models.JSONField(default=dict)
    status_mapping = models.JSONField(default=dict)
    sla_mapping = models.JSONField(default=dict)
    sync_mode = models.CharField(max_length=20, choices=SyncMode.choices, default=SyncMode.SIMULATION)
    write_permitted = models.BooleanField(default=False)
    sandbox_verified = models.BooleanField(default=False)
    last_cursor = models.CharField(max_length=120, blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class SyncRun(models.Model):
    class Mode(models.TextChoices):
        SIMULATION = "simulation", "Simulation (dry-run)"
        IMPORT = "import", "Import"
        WEBHOOK = "webhook", "Webhook"
        WRITE_BACK = "write_back", "Write-back"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    connector = models.ForeignKey(ConnectorConfig, on_delete=models.CASCADE, related_name="sync_runs")
    mode = models.CharField(max_length=20, choices=Mode.choices, default=Mode.SIMULATION)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)
    idempotency_key = models.CharField(max_length=120, unique=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    fetched_count = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)
    cursor_before = models.CharField(max_length=120, blank=True, default="")
    cursor_after = models.CharField(max_length=120, blank=True, default="")
    error_summary = models.TextField(blank=True, default="")
    change_log = models.JSONField(default=list)

    class Meta:
        ordering = ["-started_at", "-pk"]
        indexes = [models.Index(fields=["connector", "-started_at"], name="syncrun_conn_started_idx")]


class SavedScenario(models.Model):
    name = models.CharField(max_length=120, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="saved_scenarios"
    )
    config = models.JSONField(default=dict)
    summary_metrics = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self) -> str:
        return self.name
