from django.conf import settings
from django.db import models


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

    external_id = models.CharField(max_length=80, unique=True)
    category = models.CharField(max_length=60)
    created_at = models.DateTimeField()
    due_at = models.DateTimeField()
    impact = models.PositiveSmallIntegerField()
    estimated_effort_minutes = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices)
    source_batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=["status", "due_at", "external_id"])]
        constraints = [
            models.CheckConstraint(condition=models.Q(impact__lte=100), name="case_impact_pct"),
            models.CheckConstraint(condition=models.Q(estimated_effort_minutes__gt=0), name="case_positive_effort"),
            models.CheckConstraint(condition=models.Q(due_at__gte=models.F("created_at")), name="case_valid_dates"),
            models.CheckConstraint(condition=models.Q(status__in=["open", "closed"]), name="case_valid_status"),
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
    comparison = models.ForeignKey(SimulationComparison, on_delete=models.PROTECT, related_name="work_queues")
    policy = models.ForeignKey(PolicyVersion, on_delete=models.PROTECT)
    day = models.PositiveSmallIntegerField()
    excluded_count = models.PositiveIntegerField(default=0)
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["comparison", "day"], name="one_queue_per_comparison_day")]


class WorkItem(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Available"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        DEFERRED = "deferred", "Deferred"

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
