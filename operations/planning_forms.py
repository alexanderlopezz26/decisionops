"""Forms for Decision Center, Resources, Scenario Lab, Connectors, and Execution Logs."""
from __future__ import annotations

from django import forms

from .connectors import MAX_UPLOAD_BYTES
from .models import ColumnMappingPreset, ConnectorConfig, PlanningProfile, Resource, Team, WorkItem, WorkItemLog
from .resource_planner import SOLVER_CHOICES
from .scenario_lab import SUPPORTED_DISTRIBUTIONS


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
