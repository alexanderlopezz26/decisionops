from django import forms

from .day_planning import OPTIMIZED
from .ingestion import MAX_BYTES
from .models import Case
from .replanning import REPLAN_STRATEGIES


class ImportForm(forms.Form):
    file = forms.FileField(label="CSV file", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > MAX_BYTES:
            raise forms.ValidationError("CSV exceeds the 2 MiB limit.")
        return upload


class BacklogForm(forms.Form):
    status = forms.ChoiceField(choices=[("", "All statuses"), *Case.Status.choices], required=False)
    category = forms.CharField(max_length=60, required=False)
    due_before = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean_category(self):
        category = self.cleaned_data["category"]
        if category and not category.isprintable():
            raise forms.ValidationError("Use printable characters.")
        return category


class SimulationForm(forms.Form):
    as_of = forms.DateTimeField(label="Reference time (UTC)", widget=forms.DateTimeInput(
        format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"},
    ))
    capacity = forms.IntegerField(label="Capacity per day (minutes)", min_value=0, max_value=1440, initial=480)
    days = forms.IntegerField(label="Horizon (days)", min_value=1, max_value=30, initial=5)

    def clean_as_of(self):
        value = self.cleaned_data["as_of"]
        if not 1900 <= value.year <= 2100:
            raise forms.ValidationError("Choose a reference year between 1900 and 2100.")
        return value


class DayCapacityForm(forms.Form):
    capacity = forms.IntegerField(label="Alternative minutes", min_value=0, max_value=1440)
    objective = forms.ChoiceField(choices=OPTIMIZED, required=False)


class ReplanForm(forms.Form):
    resume = forms.DateTimeField(label="Resume time (UTC)", widget=forms.DateTimeInput(
        format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "step": "1"},
    ))
    strategy = forms.ChoiceField(choices=REPLAN_STRATEGIES)
    multi_window = forms.BooleanField(label="Use multiple free gaps", required=False,
                                     help_text="Exact preview for Maximum impact or Protect deadlines.")


class PublishQueueForm(forms.Form):
    policy = forms.ChoiceField(choices=[("fifo", "FIFO"), ("weighted", "Weighted")])
    day = forms.IntegerField(min_value=1, max_value=30)


class WorkItemForm(forms.Form):
    action = forms.ChoiceField(choices=[(action, action) for action in ("claim", "release", "complete", "defer")])
    actual_minutes = forms.IntegerField(min_value=1, max_value=100_000, required=False)
    reason = forms.CharField(max_length=240, required=False)

    def clean(self):
        data = super().clean()
        if data.get("action") == "complete" and not data.get("actual_minutes") and "actual_minutes" not in self.errors:
            self.add_error("actual_minutes", "Enter the actual effort in minutes.")
        if data.get("action") == "defer" and not data.get("reason") and "reason" not in self.errors:
            self.add_error("reason", "Enter a reason for deferring this case.")
        return data
