from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
import json
from datetime import date

from apps.common.display_labels import role_display_label, task_display_label
from apps.common.models import GlobalSettings
from .models import EmployeeProfile, RecurringSlotPreference, WeeklyHoursChange

User = get_user_model()

SKILL_CHOICES = [
    ("KL", "KL – Küchenleitung"), ("K", "K – Küche"), ("FD", "FD – Frühdienst"),
    ("S", "S – Spüler"), ("H", "H – Hausputz"), ("HR", "HR – Hausrunde"),
    ("HL", "HL – Hausputzleitung"), ("P", "P – Projekt / Hausmeister"),
    ("P_gruen", "P_gruen – Projekt / Ausbildung"), ("W", "W – Wäsche"), ("B", "B – Büro"),
]
SKILL_CODES = {code for code, _ in SKILL_CHOICES}
PREFERENCE_LEVELS = ((0, "Gern"), (3, "Okay"), (8, "Ungern"), (25, "Nur Notfall"))
WEEKDAY_CHOICES = [(0, "Montag"), (1, "Dienstag"), (2, "Mittwoch"), (3, "Donnerstag"), (4, "Freitag"), (5, "Samstag"), (6, "Sonntag")]


class ProfileNotificationForm(forms.ModelForm):
    class Meta:
        model = EmployeeProfile
        fields = (
            "email_on_roster_publish", "email_on_replacement_request",
            "email_on_absence_decision", "email_weekly_summary", "prefer_push_over_email",
        )
        widgets = {name: forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300 text-primary-600 focus:ring-primary-500"}) for name in fields}
        labels = {
            "prefer_push_over_email": "Bei aktivem Handy-Push keine zusätzlichen E-Mails senden",
        }


class AvailabilityPeriodForm(forms.Form):
    start = forms.DateField(label="Verfügbar ab", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}))
    end = forms.DateField(label="Verfügbar bis", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("start") and cleaned.get("end") and cleaned["end"] < cleaned["start"]:
            self.add_error("end", "Das Ende darf nicht vor dem Beginn liegen.")
        return cleaned


class StaffAvailabilityPeriodForm(AvailabilityPeriodForm):
    employee = forms.ModelChoiceField(
        label="Ferienhelfer",
        queryset=EmployeeProfile.objects.none(),
        empty_label="Ferienhelfer auswählen",
        widget=forms.Select(attrs={"class": "form-input"}),
    )
    start = forms.DateField(label="Von", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}))
    end = forms.DateField(label="Bis", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = EmployeeProfile.objects.select_related("user").filter(
            role_type="FERIE", user__is_active=True,
        ).order_by("short_name")
        self.order_fields(("employee", "start", "end"))


class AvailabilityPeriodsForm(forms.Form):
    availability_periods = forms.CharField(required=False, widget=forms.HiddenInput())

    def clean_availability_periods(self):
        raw = self.cleaned_data.get("availability_periods", "")
        try:
            periods = json.loads(raw or "[]")
        except (TypeError, ValueError):
            raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
        if not isinstance(periods, list):
            raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
        cleaned = []
        for period in periods:
            if not isinstance(period, dict):
                raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
            try:
                start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
            except (KeyError, TypeError, ValueError):
                raise forms.ValidationError("Bitte Start- und Enddatum für jeden Zeitraum angeben.")
            if end < start:
                raise forms.ValidationError("Das Ende darf nicht vor dem Beginn liegen.")
            cleaned.append({"start": start.isoformat(), "end": end.isoformat()})
        return cleaned


class WeeklyHoursChangeForm(forms.ModelForm):
    class Meta:
        model = WeeklyHoursChange
        fields = ("effective_from", "weekly_hours")
        widgets = {
            "effective_from": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "weekly_hours": forms.NumberInput(attrs={"min": 0, "step": "0.01", "class": "form-input"}),
        }

    def __init__(self, *args, employee=None, **kwargs):
        self.employee = employee
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        effective_from = cleaned.get("effective_from")
        if self.employee and effective_from and WeeklyHoursChange.objects.filter(
            employee=self.employee, effective_from=effective_from,
        ).exclude(pk=self.instance.pk).exists():
            self.add_error("effective_from", "Für diesen Stichtag gibt es bereits eine Stundenänderung.")
        return cleaned


class EmployeeForm(forms.ModelForm):
    availability_periods = forms.CharField(required=False, widget=forms.HiddenInput())
    preferences = forms.CharField(required=False, widget=forms.HiddenInput())
    weekly_hours_changes = forms.CharField(required=False, widget=forms.HiddenInput())
    slot_preferences = forms.CharField(required=False, widget=forms.HiddenInput())
    email = forms.EmailField(label="E-Mail-Adresse", required=True)
    simple_mode = forms.BooleanField(label="Einfacher Modus – schlichte Handy-Ansicht", required=False)
    skills = forms.MultipleChoiceField(label="Fähigkeiten", choices=SKILL_CHOICES, required=False, widget=forms.CheckboxSelectMultiple)
    allowed_weekdays = forms.MultipleChoiceField(label="Erlaubte Wochentage", choices=WEEKDAY_CHOICES, required=False, widget=forms.CheckboxSelectMultiple)
    is_staff = forms.BooleanField(
        label="Verwaltungs- & Planungsrechte – darf Buchungen, Team & Dienstplan verwalten",
        required=False,
    )

    class Meta:
        model = EmployeeProfile
        fields = ("short_name", "birth_date", "employment_start_date", "employment_end_date", "role_type", "skills", "can_m", "only_half_day", "weekly_hours", "annual_vacation_days", "max_days_month", "max_consecutive_days", "simple_mode", "allowed_weekdays", "availability_periods")
        widgets = {
            "short_name": forms.TextInput(attrs={"class": "form-input", "placeholder": "z.B. Alex"}),
            "birth_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "employment_start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "employment_end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "role_type": forms.Select(attrs={"class": "form-input"}),
            "weekly_hours": forms.NumberInput(attrs={"min": 0, "step": "0.01", "class": "form-input"}),
            "annual_vacation_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "max_days_month": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "max_consecutive_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
        }

    def __init__(self, *args, **kwargs):
        self.user_instance = kwargs.pop("user_instance", None)
        self.request_user = kwargs.pop("request_user", None)
        is_create = kwargs.pop("is_create", None)
        super().__init__(*args, **kwargs)
        self.is_create = is_create if is_create is not None else not bool(self.instance.pk)
        self.fields["weekly_hours"].required = False
        self.fields["annual_vacation_days"].required = False
        global_settings = GlobalSettings.load()
        self.fields["skills"].choices = [
            (code, f"{code} – {task_display_label(code, label.partition(' – ')[2], global_settings)}")
            for code, label in SKILL_CHOICES
        ]
        self.fields["role_type"].choices = [("", "---------")] + [
            (code, role_display_label(code, label, global_settings))
            for code, label in EmployeeProfile.ROLE_CHOICES
        ]
        if (
            self.is_create and not self.is_bound
            and "simple_mode" not in self.initial
            and not self.initial.get("is_staff", False)
        ):
            self.fields["simple_mode"].initial = True
        settings_object = global_settings
        global_start_date = settings_object.timekeeping_start_date
        self.fields["employment_start_date"].help_text = (
            f"Leer = globaler Start ({global_start_date:%d.%m.%Y})"
            if global_start_date else "Leer = kein globaler Start festgelegt"
        )
        if not (self.instance and self.instance.pk):
            self.create_defaults = {
                "weekly_hours": settings_object.default_weekly_hours,
                "annual_vacation_days": settings_object.default_annual_vacation_days,
                "max_days_month": settings_object.default_max_days_month,
                "max_consecutive_days": settings_object.default_max_consecutive_days,
            }
            for field, value in self.create_defaults.items():
                self.fields[field].initial = value
            if global_start_date:
                self.fields["employment_start_date"].initial = max(global_start_date, timezone.localdate())
            for field in ("max_days_month", "max_consecutive_days"):
                self.fields[field].required = False
        self.fields["availability_periods"].widget = forms.HiddenInput()
        self.fields["preferences"].widget = forms.HiddenInput()
        self.fields["weekly_hours_changes"].widget = forms.HiddenInput()
        self.fields["slot_preferences"].widget = forms.HiddenInput()
        if not (self.instance and self.instance.pk):
            if self.initial.get("role_type") == "ORT":
                self.fields["weekly_hours"].initial = 0
                self.fields["annual_vacation_days"].initial = 0
        if self.instance and self.instance.pk:
            self.fields["availability_periods"].initial = json.dumps(self.instance.availability_periods)
            self.fields["preferences"].initial = json.dumps(self.instance.preferences or {})
            self.fields["weekly_hours_changes"].initial = json.dumps([
                {
                    "effective_from": change.effective_from.isoformat(),
                    "weekly_hours": str(change.weekly_hours),
                }
                for change in self.instance.hours_changes.all()
            ])
            self.fields["slot_preferences"].initial = json.dumps([
                {
                    "weekday": preference.weekday,
                    "part_of_day": preference.part_of_day,
                    "reason": preference.reason,
                    "pause_in_school_holidays": preference.pause_in_school_holidays,
                }
                for preference in self.instance.slot_preferences.all()
            ])
            self.fields["email"].initial = self.instance.user.email
            self.fields["is_staff"].initial = self.instance.user.is_staff
            self.fields["skills"].initial = self.instance.skills
            self.fields["allowed_weekdays"].initial = [str(day) for day in self.instance.allowed_weekdays]
        else:
            self.fields["weekly_hours_changes"].initial = "[]"
            self.fields["slot_preferences"].initial = "[]"
        self.fields["email"].widget.attrs["class"] = "form-input"

    def clean_preferences(self):
        if "preferences" not in self.data:
            return None
        raw = self.cleaned_data.get("preferences", "")
        if not raw or not str(raw).strip():
            return {}
        try:
            prefs = json.loads(raw)
        except (TypeError, ValueError):
            raise forms.ValidationError("Bitte gültige Aufgaben-Präferenzen angeben.")
        if not isinstance(prefs, dict):
            raise forms.ValidationError("Bitte gültige Aufgaben-Präferenzen angeben.")
        cleaned_prefs = {}
        for task, cost in prefs.items():
            if task not in SKILL_CODES:
                continue
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or int(cost) != cost or int(cost) < 0:
                raise forms.ValidationError("Präferenz-Werte müssen ganze Zahlen ab 0 sein.")
            cleaned_prefs[task] = int(cost)
        return cleaned_prefs

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("employment_start_date") and cleaned.get("employment_end_date")
            and cleaned["employment_end_date"] < cleaned["employment_start_date"]
        ):
            self.add_error("employment_end_date", "Das Ende darf nicht vor dem Beginn liegen.")
        if cleaned.get("role_type") == "ORT" and not self.instance.pk:
            cleaned["weekly_hours"] = cleaned["weekly_hours"] or 0
            cleaned["annual_vacation_days"] = cleaned["annual_vacation_days"] or 0
        for field in ("weekly_hours", "annual_vacation_days", "max_days_month", "max_consecutive_days"):
            if cleaned.get(field) is None:
                cleaned[field] = (
                    getattr(self.instance, field) if self.instance.pk
                    else self.create_defaults[field]
                )
        prefs = cleaned.get("preferences")
        if prefs is not None:
            selected_skills = set(cleaned.get("skills") or [])
            cleaned["preferences"] = {k: v for k, v in prefs.items() if k in selected_skills}
        return cleaned

    def clean_availability_periods(self):
        raw = self.cleaned_data.get("availability_periods", "")
        try:
            periods = json.loads(raw or "[]")
        except (TypeError, ValueError):
            raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
        if not isinstance(periods, list):
            raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
        cleaned_periods = []
        for period in periods:
            if not isinstance(period, dict):
                raise forms.ValidationError("Bitte gültige Verfügbarkeitszeiträume angeben.")
            try:
                start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
            except (KeyError, TypeError, ValueError):
                raise forms.ValidationError("Bitte Start- und Enddatum für jeden Zeitraum angeben.")
            if end < start:
                raise forms.ValidationError("Das Ende darf nicht vor dem Beginn liegen.")
            cleaned_periods.append({"start": start.isoformat(), "end": end.isoformat()})
        return cleaned_periods

    def clean_weekly_hours_changes(self):
        if "weekly_hours_changes" not in self.data:
            return None
        raw = self.cleaned_data.get("weekly_hours_changes", "")
        try:
            changes = json.loads(raw or "[]")
        except (TypeError, ValueError):
            raise forms.ValidationError("Bitte gültige geplante Stundenänderungen angeben.")
        if not isinstance(changes, list):
            raise forms.ValidationError("Bitte gültige geplante Stundenänderungen angeben.")

        date_field = forms.DateField()
        hours_field = forms.DecimalField(max_digits=5, decimal_places=2, min_value=0)
        cleaned_changes, seen_dates = [], set()
        for change in changes:
            if not isinstance(change, dict):
                raise forms.ValidationError("Bitte gültige geplante Stundenänderungen angeben.")
            try:
                effective_from = date_field.clean(change["effective_from"])
                weekly_hours = hours_field.clean(change["weekly_hours"])
            except (KeyError, TypeError, forms.ValidationError):
                raise forms.ValidationError("Bitte Datum und Wochenstunden für jede Stundenänderung angeben.")
            if effective_from in seen_dates:
                raise forms.ValidationError("Für jeden Stichtag darf es nur eine Stundenänderung geben.")
            seen_dates.add(effective_from)
            cleaned_changes.append({"effective_from": effective_from, "weekly_hours": weekly_hours})
        return cleaned_changes

    def clean_slot_preferences(self):
        if "slot_preferences" not in self.data:
            return None
        raw = self.cleaned_data.get("slot_preferences", "")
        try:
            preferences = json.loads(raw or "[]")
        except (TypeError, ValueError):
            raise forms.ValidationError("Bitte gültige regelmäßige Sperrwünsche angeben.")
        if not isinstance(preferences, list):
            raise forms.ValidationError("Bitte gültige regelmäßige Sperrwünsche angeben.")

        valid_parts = {part for part, _label in RecurringSlotPreference.PART_OF_DAY_CHOICES}
        cleaned_preferences = []
        for preference in preferences:
            if not isinstance(preference, dict):
                raise forms.ValidationError("Bitte gültige regelmäßige Sperrwünsche angeben.")
            weekday = preference.get("weekday")
            part_of_day = preference.get("part_of_day")
            reason = preference.get("reason", "")
            pause = preference.get("pause_in_school_holidays", True)
            if (
                type(weekday) is not int or weekday not in range(7)
                or not isinstance(part_of_day, str) or part_of_day not in valid_parts
            ):
                raise forms.ValidationError("Bitte Wochentag und Tageshälfte für jeden Sperrwunsch angeben.")
            if not isinstance(reason, str) or len(reason) > 100:
                raise forms.ValidationError("Der Grund darf höchstens 100 Zeichen lang sein.")
            if type(pause) is not bool:
                raise forms.ValidationError("Die Ferienpause muss als Ja/Nein-Wert angegeben werden.")
            cleaned_preferences.append({
                "weekday": weekday,
                "part_of_day": part_of_day,
                "reason": reason.strip(),
                "pause_in_school_holidays": pause,
            })
        return cleaned_preferences

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        qs = User.objects.filter(email__iexact=email)
        if self.user_instance:
            qs = qs.exclude(pk=self.user_instance.pk)
        if qs.exists():
            raise forms.ValidationError("Diese E-Mail-Adresse wird bereits verwendet.")
        return email

    @transaction.atomic
    def save(self, commit=True):
        profile = super().save(commit=False)
        if not commit:
            return profile
        if self.user_instance:
            user = self.user_instance
            user.email = self.cleaned_data["email"]
            user.is_staff = self.cleaned_data["is_staff"] or (
                user.pk == getattr(self.request_user, "pk", None) and user.is_staff
            )
            user.is_superuser = False
            user.save()
        else:
            user = User.objects.create_user(
                email=self.cleaned_data["email"],
                password=None,
                is_staff=self.cleaned_data["is_staff"],
                is_superuser=False,
                is_active=True,
            )
        if profile.role_type == "ORT" and not self.user_instance:
            user.set_unusable_password()
            user.save(update_fields=["password"])
            profile.weekly_hours = profile.weekly_hours or 0
            profile.annual_vacation_days = profile.annual_vacation_days or 0
            profile.email_on_roster_publish = False
            profile.email_on_replacement_request = True
            profile.email_on_absence_decision = False
            profile.email_weekly_summary = False
        profile.user = user
        profile.skills = list(self.cleaned_data["skills"])
        profile.allowed_weekdays = sorted(int(day) for day in self.cleaned_data["allowed_weekdays"])
        profile.availability_periods = self.cleaned_data["availability_periods"]
        if self.cleaned_data.get("preferences") is not None:
            profile.preferences = self.cleaned_data["preferences"]
        profile.save()
        changes = self.cleaned_data.get("weekly_hours_changes")
        if changes is not None:
            dates = [change["effective_from"] for change in changes]
            profile.hours_changes.exclude(effective_from__in=dates).delete()
            for change in changes:
                profile.hours_changes.update_or_create(
                    effective_from=change["effective_from"],
                    defaults={"weekly_hours": change["weekly_hours"]},
                )
        slot_preferences = self.cleaned_data.get("slot_preferences")
        if slot_preferences is not None:
            profile.slot_preferences.all().delete()
            RecurringSlotPreference.objects.bulk_create([
                RecurringSlotPreference(employee=profile, **preference)
                for preference in slot_preferences
            ])
        return profile
