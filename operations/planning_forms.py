"""Forms for Decision Center, Resources, Scenario Lab, Connectors, and Execution Logs."""
from __future__ import annotations

from django import forms

from .connectors import MAX_UPLOAD_BYTES
from .models import Case, ColumnMappingPreset, ConnectorConfig, PlanningProfile, Resource, Team, WorkItem, WorkItemLog
from .profiles import profile_enabled_fields
from .resource_planner import SOLVER_CHOICES
from .scenario_lab import SUPPORTED_DISTRIBUTIONS

PROFILE_OPTIONAL_FIELDS = [
    ("work_type", "Work type"),
    ("priority", "Priority"),
    ("sla_target_minutes", "SLA target (min)"),
    ("required_skills", "Required skills"),
    ("dependencies", "Task dependencies"),
    ("cost", "Estimated cost"),
    ("constraints", "Execution windows & team/shift rules"),
]

WEEKDAY_CHOICES = [
    ("0", "Mon"),
    ("1", "Tue"),
    ("2", "Wed"),
    ("3", "Thu"),
    ("4", "Fri"),
    ("5", "Sat"),
    ("6", "Sun"),
]


class PlanningProfileForm(forms.Form):
    slug = forms.SlugField(label="Profile slug", max_length=60)
    name = forms.CharField(label="Profile name", max_length=120)
    domain = forms.ChoiceField(label="Domain", choices=PlanningProfile.Domain.choices, initial=PlanningProfile.Domain.CUSTOM)
    description = forms.CharField(label="Description", max_length=300, required=False)
    enabled_fields = forms.MultipleChoiceField(
        label="Enabled operational fields",
        choices=PROFILE_OPTIONAL_FIELDS,
        initial=["work_type", "priority", "sla_target_minutes", "required_skills", "cost"],
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    work_types = forms.CharField(
        label="Work types (comma-separated)",
        max_length=300,
        required=False,
        initial="incident, request, maintenance",
    )
    sla_critical = forms.IntegerField(label="Critical SLA (min)", min_value=15, max_value=43200, initial=240)
    sla_high = forms.IntegerField(label="High SLA (min)", min_value=15, max_value=43200, initial=480)
    sla_medium = forms.IntegerField(label="Medium SLA (min)", min_value=15, max_value=43200, initial=1440)
    sla_low = forms.IntegerField(label="Low SLA (min)", min_value=15, max_value=43200, initial=4320)
    custom_fields_spec = forms.CharField(
        label="Custom fields (one per line: name:string or name:choice:a|b)",
        max_length=600,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "zone:string\nservice_tier:choice:tier1|tier2"}),
    )

    def build_schema_config(self) -> dict:
        cd = self.cleaned_data
        work_types = [w.strip().lower() for w in (cd.get("work_types") or "").split(",") if w.strip()] or ["incident"]
        custom_fields = []
        for raw_line in (cd.get("custom_fields_spec") or "").splitlines():
            line = raw_line.strip()
            if not line or ":" not in line:
                continue
            parts = [p.strip() for p in line.split(":")]
            fname = parts[0].lower().replace(" ", "_")[:40]
            ftype = parts[1].lower() if len(parts) > 1 else "string"
            if ftype not in {"string", "number", "boolean", "choice"}:
                ftype = "string"
            spec = {"name": fname, "type": ftype, "required": False}
            if ftype == "choice":
                opts = [o.strip() for o in (parts[2] if len(parts) > 2 else "").split("|") if o.strip()]
                spec["options"] = opts or ["standard", "priority"]
            custom_fields.append(spec)
        return {
            "enabled_fields": list(cd.get("enabled_fields") or []),
            "work_types": work_types,
            "sla_minutes_by_priority": {
                "critical": cd["sla_critical"],
                "high": cd["sla_high"],
                "medium": cd["sla_medium"],
                "low": cd["sla_low"],
            },
            "custom_fields": custom_fields,
        }


class ResourceEditForm(forms.Form):
    name = forms.CharField(label="Resource name", max_length=120)
    team = forms.ModelChoiceField(label="Team", queryset=Team.objects.filter(is_active=True), required=False)
    shift_name = forms.ChoiceField(label="Shift", choices=Resource.Shift.choices)
    shift_start_minute = forms.IntegerField(label="Shift start (min)", min_value=0, max_value=1425)
    shift_end_minute = forms.IntegerField(label="Shift end (min)", min_value=15, max_value=1440)
    daily_capacity_minutes = forms.IntegerField(label="Daily capacity (min)", min_value=15, max_value=1440)
    max_load_pct = forms.IntegerField(label="Max load (%)", min_value=10, max_value=100)
    skills = forms.CharField(label="Skills (comma-separated)", max_length=400, required=False)
    hourly_cost = forms.DecimalField(label="Hourly cost", min_value=0, max_digits=8, decimal_places=2)
    is_active = forms.BooleanField(label="Active resource", required=False)
    available = forms.BooleanField(label="Available in schedule", required=False)
    weekdays = forms.MultipleChoiceField(
        label="Working weekdays",
        choices=WEEKDAY_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    unavailable_windows = forms.CharField(
        label="Unavailable windows (e.g. 210-240, 360-390)",
        max_length=200,
        required=False,
    )
    max_cases_per_day = forms.IntegerField(label="Max cases/day (optional)", min_value=1, max_value=200, required=False)
    excluded_categories = forms.CharField(label="Excluded categories (comma-separated)", max_length=240, required=False)
    preferred_work_types = forms.CharField(label="Preferred work types (comma-separated)", max_length=240, required=False)

    def clean(self):
        data = super().clean()
        start = data.get("shift_start_minute")
        end = data.get("shift_end_minute")
        if start is not None and end is not None and end <= start:
            self.add_error("shift_end_minute", "Shift end must be greater than shift start.")
        raw_win = (data.get("unavailable_windows") or "").strip()
        parsed_windows = []
        if raw_win:
            for chunk in raw_win.split(","):
                part = chunk.strip()
                if not part:
                    continue
                if "-" not in part:
                    self.add_error("unavailable_windows", "Use start-end minute pairs like 210-240.")
                    break
                a, b = part.split("-", 1)
                try:
                    w_start, w_end = int(a.strip()), int(b.strip())
                except ValueError:
                    self.add_error("unavailable_windows", "Use integer minute pairs like 210-240.")
                    break
                if not (0 <= w_start < w_end <= 1440):
                    self.add_error("unavailable_windows", "Unavailable windows must be within 0..1440 with start < end.")
                    break
                parsed_windows.append([w_start, w_end])
        data["parsed_unavailable_windows"] = parsed_windows
        return data


class CaseEditForm(forms.Form):
    profile = forms.ModelChoiceField(label="Planning profile", queryset=PlanningProfile.objects.all(), required=False)
    external_id = forms.CharField(label="Case ID", max_length=80)
    category = forms.CharField(label="Category", max_length=60)
    status = forms.ChoiceField(label="Status", choices=Case.Status.choices, initial=Case.Status.OPEN)
    created_at = forms.DateTimeField(
        label="Received at (UTC)",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    due_at = forms.DateTimeField(
        label="Due date (UTC)",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    impact = forms.IntegerField(label="Business impact (0–100)", min_value=0, max_value=100, initial=65)
    estimated_effort_minutes = forms.IntegerField(label="Estimated effort (min)", min_value=1, max_value=100_000, initial=45)
    work_type = forms.CharField(label="Work type", max_length=40, required=False, initial="incident")
    priority = forms.ChoiceField(label="Priority", choices=Case.Priority.choices, required=False, initial=Case.Priority.MEDIUM)
    sla_target_minutes = forms.IntegerField(label="SLA target (min)", min_value=1, max_value=100_000, required=False)
    cost = forms.DecimalField(label="Estimated cost", min_value=0, max_digits=10, decimal_places=2, required=False, initial=0)
    required_skills = forms.CharField(label="Required skills (comma-separated)", max_length=300, required=False)
    dependencies = forms.CharField(label="Dependencies (case IDs, comma-separated)", max_length=300, required=False)
    earliest_start_minute = forms.IntegerField(label="Earliest start (min)", min_value=0, max_value=1425, required=False, initial=0)
    latest_finish_minute = forms.IntegerField(label="Latest finish (min)", min_value=15, max_value=1440, required=False, initial=1440)
    required_team = forms.CharField(label="Required team code", max_length=40, required=False)
    preferred_team = forms.CharField(label="Preferred team code", max_length=40, required=False)
    allowed_shifts = forms.CharField(label="Allowed shifts (day, swing, night)", max_length=80, required=False)
    assigned_resource = forms.ModelChoiceField(
        label="Assigned resource",
        queryset=Resource.objects.filter(is_active=True).order_by("code"),
        required=False,
    )

    def __init__(self, *args, active_profile: PlanningProfile | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.active_profile = active_profile
        self.custom_field_names: list[str] = []
        enabled = set(profile_enabled_fields(active_profile))
        optional_map = {
            "work_type": ("work_type",),
            "priority": ("priority",),
            "sla_target_minutes": ("sla_target_minutes",),
            "cost": ("cost",),
            "required_skills": ("required_skills",),
            "dependencies": ("dependencies",),
            "constraints": ("earliest_start_minute", "latest_finish_minute", "required_team", "preferred_team", "allowed_shifts"),
        }
        for key, field_names in optional_map.items():
            if key not in enabled:
                for fname in field_names:
                    self.fields.pop(fname, None)

        if active_profile and isinstance(active_profile.schema_config, dict):
            work_types = active_profile.schema_config.get("work_types") or []
            if "work_type" in self.fields and work_types:
                self.fields["work_type"] = forms.ChoiceField(
                    label="Work type",
                    choices=[(wt, wt.replace("_", " ").title()) for wt in work_types],
                    required=False,
                    initial=work_types[0],
                )
            for spec in active_profile.schema_config.get("custom_fields") or []:
                if not isinstance(spec, dict) or not spec.get("name"):
                    continue
                cname = f"custom__{spec['name']}"
                label = spec["name"].replace("_", " ").title()
                ftype = spec.get("type", "string")
                req = bool(spec.get("required", False))
                if ftype == "boolean":
                    self.fields[cname] = forms.BooleanField(label=label, required=False)
                elif ftype == "number":
                    self.fields[cname] = forms.FloatField(label=label, required=req)
                elif ftype == "choice":
                    opts = [(o, o) for o in (spec.get("options") or [])]
                    self.fields[cname] = forms.ChoiceField(label=label, choices=[("", "—"), *opts], required=req)
                else:
                    self.fields[cname] = forms.CharField(label=label, max_length=200, required=req)
                self.custom_field_names.append(spec["name"])

    def clean(self):
        data = super().clean()
        c_at = data.get("created_at")
        d_at = data.get("due_at")
        if c_at and d_at and d_at < c_at:
            self.add_error("due_at", "Due date must be on or after the received timestamp.")
        est = data.get("earliest_start_minute")
        lat = data.get("latest_finish_minute")
        if est is not None and lat is not None and lat <= est:
            self.add_error("latest_finish_minute", "Latest finish must be greater than earliest start.")
        return data


class TeamForm(forms.Form):
    code = forms.SlugField(label="Team code", max_length=40)
    name = forms.CharField(label="Team name", max_length=120)
    description = forms.CharField(label="Description", max_length=300, required=False)
    max_parallel_cases = forms.IntegerField(label="Max parallel cases", min_value=1, max_value=200, initial=10)


class ResourceForm(forms.Form):
    code = forms.SlugField(label="Resource code", max_length=40)
    name = forms.CharField(label="Resource name", max_length=120)
    team = forms.ModelChoiceField(label="Team", queryset=Team.objects.filter(is_active=True), required=False)
    shift_name = forms.ChoiceField(label="Shift", choices=Resource.Shift.choices, initial=Resource.Shift.DAY)
    shift_start_minute = forms.IntegerField(label="Shift start (min)", min_value=0, max_value=1425, initial=0)
    shift_end_minute = forms.IntegerField(label="Shift end (min)", min_value=15, max_value=1440, initial=480)
    daily_capacity_minutes = forms.IntegerField(label="Daily capacity (min)", min_value=15, max_value=1440, initial=480)
    max_load_pct = forms.IntegerField(label="Max load (%)", min_value=10, max_value=100, initial=95)
    skills = forms.CharField(
        label="Skills (comma-separated)",
        max_length=400,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "payments, billing, tier2"}),
    )
    hourly_cost = forms.DecimalField(label="Hourly cost", min_value=0, max_digits=8, decimal_places=2, initial=55)
    max_cases_per_day = forms.IntegerField(label="Max cases/day (optional)", min_value=1, max_value=200, required=False)

    def clean(self):
        data = super().clean()
        start = data.get("shift_start_minute")
        end = data.get("shift_end_minute")
        if start is not None and end is not None and end <= start:
            self.add_error("shift_end_minute", "Shift end must be greater than shift start.")
        return data


class ScenarioLabForm(forms.Form):
    name = forms.CharField(label="Scenario name", max_length=80, initial="Peak Demand & Absence Stress")
    solver = forms.ChoiceField(
        label="Solver / Policy",
        choices=[(k, v) for k, v in SOLVER_CHOICES.items() if k != "cpsat"],
        initial="sla_aware",
    )
    capacity_scale = forms.FloatField(label="Capacity multiplier", min_value=0.25, max_value=2.0, initial=1.0)
    shift_delta_minutes = forms.IntegerField(label="Shift length delta (min)", min_value=-240, max_value=240, initial=0)
    duration_multiplier = forms.FloatField(label="Duration multiplier", min_value=0.5, max_value=2.5, initial=1.0)
    deadline_shift_minutes = forms.IntegerField(label="Deadline shift (min)", min_value=-720, max_value=720, initial=0)
    cost_multiplier = forms.FloatField(label="Cost multiplier", min_value=0.5, max_value=3.0, initial=1.0)
    inject_burst_count = forms.IntegerField(label="New burst tasks", min_value=0, max_value=30, initial=0)
    inject_burst_effort = forms.IntegerField(label="Burst task effort (min)", min_value=5, max_value=240, initial=45)
    inject_burst_impact = forms.IntegerField(label="Burst task impact", min_value=1, max_value=100, initial=85)
    priority_boost_category = forms.CharField(label="Boost category (optional)", max_length=60, required=False)
    distribution = forms.ChoiceField(
        label="Uncertainty distribution",
        choices=[(d, d.capitalize()) for d in SUPPORTED_DISTRIBUTIONS],
        initial="lognormal",
    )
    arrival_rate_per_hour = forms.FloatField(label="Extra arrivals / hour", min_value=0.0, max_value=20.0, initial=0.0)
    strict_sla = forms.BooleanField(label="Strict SLA hard mode", required=False)
    enforce_skills = forms.BooleanField(label="Enforce skill constraints", required=False, initial=True)


class MappedImportForm(forms.Form):
    file = forms.FileField(
        label="CSV or Excel (.xlsx) file",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xlsx,text/csv"}),
    )
    preset = forms.ModelChoiceField(
        label="Reusable mapping preset",
        queryset=ColumnMappingPreset.objects.all(),
        required=False,
    )
    profile = forms.ModelChoiceField(
        label="Planning profile",
        queryset=PlanningProfile.objects.all(),
        required=False,
    )
    dry_run = forms.BooleanField(label="Simulation only (dry-run preview)", required=False, initial=True)

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError("File exceeds the 2 MiB limit.")
        return upload


class ColumnMappingPresetForm(forms.Form):
    name = forms.CharField(label="Preset name", max_length=120)
    profile = forms.ModelChoiceField(label="Planning profile", queryset=PlanningProfile.objects.all(), required=False)
    file_format = forms.ChoiceField(label="Format", choices=ColumnMappingPreset.FileFormat.choices, initial=ColumnMappingPreset.FileFormat.XLSX)
    col_external_id = forms.CharField(label="Case ID column", max_length=80, initial="external_id")
    col_category = forms.CharField(label="Category column", max_length=80, required=False, initial="category")
    col_created_at = forms.CharField(label="Created date column", max_length=80, required=False, initial="created_at")
    col_due_at = forms.CharField(label="Due date column", max_length=80, required=False, initial="due_at")
    col_impact = forms.CharField(label="Impact column", max_length=80, required=False, initial="impact")
    col_effort = forms.CharField(label="Effort (min) column", max_length=80, required=False, initial="estimated_effort_minutes")
    col_status = forms.CharField(label="Status column", max_length=80, required=False, initial="status")
    col_priority = forms.CharField(label="Priority column", max_length=80, required=False, initial="priority")
    col_skills = forms.CharField(label="Skills column", max_length=80, required=False, initial="required_skills")
    col_dependencies = forms.CharField(label="Dependencies column", max_length=80, required=False, initial="dependencies")
    default_category = forms.CharField(label="Default category", max_length=60, required=False, initial="general")
    default_effort = forms.IntegerField(label="Default effort (min)", min_value=1, max_value=1440, required=False, initial=30)

    def build_mapping(self) -> tuple[dict, dict]:
        cd = self.cleaned_data
        pairs = {
            "external_id": cd.get("col_external_id"),
            "category": cd.get("col_category"),
            "created_at": cd.get("col_created_at"),
            "due_at": cd.get("col_due_at"),
            "impact": cd.get("col_impact"),
            "estimated_effort_minutes": cd.get("col_effort"),
            "status": cd.get("col_status"),
            "priority": cd.get("col_priority"),
            "required_skills": cd.get("col_skills"),
            "dependencies": cd.get("col_dependencies"),
        }
        col_map = {k: v.strip() for k, v in pairs.items() if v and v.strip()}
        defaults = {}
        if cd.get("default_category"):
            defaults["category"] = cd["default_category"].strip()
        if cd.get("default_effort"):
            defaults["estimated_effort_minutes"] = cd["default_effort"]
        return col_map, defaults


class ConnectorForm(forms.Form):
    name = forms.CharField(label="Connector name", max_length=120)
    connector_type = forms.ChoiceField(label="Connector type", choices=ConnectorConfig.ConnectorType.choices)
    profile = forms.ModelChoiceField(label="Planning profile", queryset=PlanningProfile.objects.all(), required=False)
    base_url = forms.CharField(label="Endpoint URL (optional for CSV/Webhook)", max_length=300, required=False)
    auth_mode = forms.ChoiceField(label="Auth mode", choices=ConnectorConfig.AuthMode.choices, initial=ConnectorConfig.AuthMode.NONE)
    auth_secret_ref = forms.CharField(
        label="Secret environment variable name",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "SERVICENOW_API_TOKEN"}),
    )
    sync_mode = forms.ChoiceField(
        label="Sync mode",
        choices=[
            (ConnectorConfig.SyncMode.SIMULATION, "Simulation (dry-run)"),
            (ConnectorConfig.SyncMode.READ_ONLY, "Read-only import"),
        ],
        initial=ConnectorConfig.SyncMode.SIMULATION,
    )


class WorkItemLogForm(forms.Form):
    entry_type = forms.ChoiceField(
        label="Entry type",
        choices=[
            (WorkItemLog.EntryType.COMMENT, "Comment"),
            (WorkItemLog.EntryType.INCIDENT, "Incident"),
        ],
        initial=WorkItemLog.EntryType.COMMENT,
    )
    severity = forms.ChoiceField(label="Severity", choices=WorkItemLog.Severity.choices, initial=WorkItemLog.Severity.INFO)
    message = forms.CharField(label="Details", max_length=1500)


class WorkItemReassignForm(forms.Form):
    target_user_id = forms.IntegerField(required=False)
    target_resource_id = forms.IntegerField(required=False)
    reason = forms.CharField(max_length=240, required=False)


class EnhancedWorkItemCompleteChoices:
    BREACH_CHOICES = WorkItem.BreachReason.choices
