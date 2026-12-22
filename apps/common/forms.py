from django import forms
import re

from apps.roster.services import TASK_META
from apps.users.models import EmployeeProfile
from .models import GlobalSettings, SchoolHoliday


class ThresholdListField(forms.CharField):
    row_pattern = re.compile(r"\s*(\d+)\s*(?:→|->|,)\s*(\d+)\s*")

    def prepare_value(self, value):
        if isinstance(value, (list, tuple)):
            return "\n".join(f"{threshold} → {workers}" for threshold, workers in value)
        return value

    def clean(self, value):
        raw = super().clean(value)
        pairs = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            match = self.row_pattern.fullmatch(line)
            if not match:
                raise forms.ValidationError("Jede Zeile muss das Format ‚Gäste → Helfer‘ haben.")
            pairs.append((int(match.group(1)), int(match.group(2))))
        pairs.sort()
        if not pairs:
            raise forms.ValidationError("Bitte mindestens eine Schwelle eintragen.")
        if len({threshold for threshold, _ in pairs}) != len(pairs):
            raise forms.ValidationError("Jede Gäste-Schwelle darf nur einmal vorkommen.")
        if any(pairs[index][1] > pairs[index + 1][1] for index in range(len(pairs) - 1)):
            raise forms.ValidationError("Die Helferzahl darf mit steigender Gästezahl nicht sinken.")
        return [list(pair) for pair in pairs]


class GlobalSettingsForm(forms.ModelForm):
    TASK_LABELS = tuple((code, label) for code, label, _ in TASK_META)
    ROLE_LABELS = tuple(EmployeeProfile.ROLE_CHOICES)
    kitchen_thresholds = ThresholdListField(
        label="Küchenhelfer",
        help_text="Eine Zeile pro Regel, zum Beispiel: 30 → 1 (ab 30 Gästen ein Küchenhelfer).",
        widget=forms.Textarea(attrs={"rows": 5, "class": "form-input font-mono"}),
    )
    housekeeping_thresholds = ThresholdListField(
        label="Hausputz",
        help_text="Eine Zeile pro Regel im Format Gäste → Helfer.",
        widget=forms.Textarea(attrs={"rows": 4, "class": "form-input font-mono"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for code, label in self.TASK_LABELS:
            self.fields[f"task_label_{code}"] = forms.CharField(
                label=f"{code} – {label}", required=False, max_length=80,
                initial=(self.instance.task_label_overrides or {}).get(code, ""),
                widget=forms.TextInput(attrs={"class": "form-input", "placeholder": label}),
            )
        for code, label in self.ROLE_LABELS:
            self.fields[f"role_label_{code}"] = forms.CharField(
                label=f"{code} – {label}", required=False, max_length=80,
                initial=(self.instance.role_label_overrides or {}).get(code, ""),
                widget=forms.TextInput(attrs={"class": "form-input", "placeholder": label}),
            )

    @property
    def task_label_fields(self):
        return [(code, self[f"task_label_{code}"]) for code, _ in self.TASK_LABELS]

    @property
    def role_label_fields(self):
        return [(code, self[f"role_label_{code}"]) for code, _ in self.ROLE_LABELS]

    def save(self, commit=True):
        self.instance.task_label_overrides = {
            code: self.cleaned_data[f"task_label_{code}"].strip()
            for code, _ in self.TASK_LABELS
            if self.cleaned_data.get(f"task_label_{code}", "").strip()
        }
        self.instance.role_label_overrides = {
            code: self.cleaned_data[f"role_label_{code}"].strip()
            for code, _ in self.ROLE_LABELS
            if self.cleaned_data.get(f"role_label_{code}", "").strip()
        }
        return super().save(commit=commit)

    class Meta:
        model = GlobalSettings
        fields = (
            "timekeeping_start_date", "default_weekly_hours", "default_annual_vacation_days",
            "default_max_days_month", "default_max_consecutive_days", "kitchen_thresholds",
            "double_service_guest_threshold", "housekeeping_thresholds", "office_enabled",
            "office_weekday", "laundry_enabled", "laundry_weekday", "house_round_enabled",
            "staff_breakfast_enabled",
        )
        widgets = {
            "timekeeping_start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "default_weekly_hours": forms.NumberInput(attrs={"min": 0, "step": "0.01", "class": "form-input"}),
            "default_annual_vacation_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "default_max_days_month": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "default_max_consecutive_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "double_service_guest_threshold": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "office_weekday": forms.Select(attrs={"class": "form-input"}),
            "laundry_weekday": forms.Select(attrs={"class": "form-input"}),
            "office_enabled": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300 text-primary-600 focus:ring-primary-500"}),
            "laundry_enabled": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300 text-primary-600 focus:ring-primary-500"}),
            "house_round_enabled": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300 text-primary-600 focus:ring-primary-500"}),
            "staff_breakfast_enabled": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300 text-primary-600 focus:ring-primary-500"}),
        }


class SchoolHolidayForm(forms.ModelForm):
    class Meta:
        model = SchoolHoliday
        fields = ("name", "start_date", "end_date")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "z. B. Sommerferien 2027"}),
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
        }