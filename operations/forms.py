from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from .accounts import USER_ROLES
from .day_planning import OPTIMIZED
from .ingestion import MAX_BYTES
from .models import Case, WorkItem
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
    priority = forms.ChoiceField(choices=[("", "All priorities"), *Case.Priority.choices], required=False)
    work_type = forms.CharField(label="Work type", max_length=40, required=False)
    skill = forms.CharField(label="Required skill", max_length=40, required=False)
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
    policy = forms.ChoiceField(choices=[("fifo", "FIFO"), ("weighted", "Weighted"), ("sla_aware", "SLA-Aware")])
    day = forms.IntegerField(min_value=1, max_value=30)


class WorkItemForm(forms.Form):
    action = forms.ChoiceField(choices=[(action, action) for action in ("claim", "release", "complete", "defer")])
    actual_minutes = forms.IntegerField(min_value=1, max_value=100_000, required=False)
    reason = forms.CharField(max_length=240, required=False)
    breach_reason = forms.ChoiceField(
        choices=[("", "—"), *[(k, v) for k, v in WorkItem.BreachReason.choices if k]],
        required=False,
    )

    def clean(self):
        data = super().clean()
        if data.get("action") == "complete" and not data.get("actual_minutes") and "actual_minutes" not in self.errors:
            self.add_error("actual_minutes", "Enter the actual effort in minutes.")
        if data.get("action") == "defer" and not data.get("reason") and "reason" not in self.errors:
            self.add_error("reason", "Enter a reason for deferring this case.")
        return data


class InitialSetupForm(forms.Form):
    username = forms.CharField(label="Administrator username", max_length=150)
    full_name = forms.CharField(label="Full name (optional)", max_length=150, required=False)
    email = forms.EmailField(label="Email (optional)", required=False)
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password_confirm = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if not username or any(ch.isspace() for ch in username):
            raise forms.ValidationError("Use a username without spaces.")
        return username

    def clean(self):
        data = super().clean()
        password = data.get("password")
        confirm = data.get("password_confirm")
        if password and confirm and password != confirm:
            self.add_error("password_confirm", "Passwords do not match.")
        elif password:
            User = get_user_model()
            candidate = User(username=data.get("username", ""), email=data.get("email", ""))
            try:
                validate_password(password, user=candidate)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return data


class CreateUserForm(InitialSetupForm):
    username = forms.CharField(label="Username", max_length=150)
    role = forms.ChoiceField(label="Role", choices=USER_ROLES, initial="operator")

    def clean_username(self):
        username = super().clean_username()
        User = get_user_model()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("A user with this username already exists.")
        return username


class AdminPasswordResetForm(forms.Form):
    new_password = forms.CharField(
        label="New password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    confirm_password = forms.CharField(
        label="Confirm new password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        data = super().clean()
        pw = data.get("new_password")
        confirm = data.get("confirm_password")
        if pw and confirm and pw != confirm:
            self.add_error("confirm_password", "Passwords do not match.")
        return data
