from django import forms
from django.utils import timezone

from .models import AbsenceRequest, WishBlock


class AbsenceForm(forms.ModelForm):
    class Meta:
        model = AbsenceRequest
        fields = ("employee", "absence_type", "start_date", "end_date", "status", "reason")
        labels = {
            "employee": "Mitarbeiter",
            "absence_type": "Art",
            "start_date": "Von",
            "end_date": "Bis",
            "status": "Status",
            "reason": "Grund / Bemerkung",
        }
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "reason": forms.TextInput(attrs={"placeholder": "z.B. Blockunterricht, Familienfeier …"}),
        }

    def __init__(self, *args, direct_approved=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.direct_approved = direct_approved
        self.fields["absence_type"].choices = [
            choice for choice in self.fields["absence_type"].choices if choice[0] != "KR"
        ]
        if direct_approved:
            self.fields["status"].initial = "APPROVED"
            self.fields["status"].required = False
            self.fields["status"].widget = forms.HiddenInput()

    def clean_status(self):
        if self.direct_approved:
            return "APPROVED"
        return self.cleaned_data.get("status") or "PENDING"

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "Das Ende darf nicht vor dem Beginn liegen.")
        return cleaned


class EmployeeAbsenceForm(forms.ModelForm):
    EMPLOYEE_TYPE_CHOICES = [
        ("F", "Freiwunsch"),
        ("U", "Urlaubswunsch"),
        ("SC", "Berufsschule / Seminar"),
    ]

    absence_type = forms.ChoiceField(label="Art", choices=EMPLOYEE_TYPE_CHOICES)

    class Meta:
        model = AbsenceRequest
        fields = ("absence_type", "start_date", "end_date", "reason")
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "reason": forms.TextInput(attrs={"placeholder": "Optional, z.B. Geburtstag oder Schulblock"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "Das Ende darf nicht vor dem Beginn liegen.")
        absence_type = cleaned.get("absence_type")
        if (
            self.user is not None
            and self.user.is_staff
            or not start
            or not end
            or end < start
            or absence_type not in ("F", "U")
        ):
            return cleaned

        blocks = WishBlock.objects.filter(
            start_date__lte=end,
            end_date__gte=max(start, timezone.localdate()),
        )
        if absence_type == "U":
            blocks = blocks.filter(block_vacation=True)
        block = blocks.first()
        if block:
            wish_type = "Freiwünsche" if absence_type == "F" else "Urlaubswünsche"
            period = f"{block.start_date:%d.%m.%Y} bis {block.end_date:%d.%m.%Y}"
            reason = f" ({block.reason})" if block.reason else ""
            self.add_error("start_date", f"{wish_type} sind im gesperrten Zeitraum {period}{reason} nicht möglich.")
        return cleaned


class WishBlockForm(forms.ModelForm):
    class Meta:
        model = WishBlock
        fields = ("start_date", "end_date", "reason", "block_vacation")
        help_texts = {
            "end_date": "Optional – leer lassen für einen einzelnen Tag",
        }
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "reason": forms.TextInput(attrs={"placeholder": "Optional, z.B. Jugendcamp mit 80 Gästen"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["end_date"].required = False

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("start_date") and not cleaned.get("end_date"):
            cleaned["end_date"] = cleaned["start_date"]
        return cleaned



class SickLeaveForm(forms.ModelForm):
    class Meta:
        model = AbsenceRequest
        fields = ("start_date", "end_date", "reason")
        labels = {"start_date": "Startdatum", "end_date": "Enddatum", "reason": "Notiz (optional)"}
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "min": timezone.localdate().isoformat()}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "reason": forms.TextInput(attrs={"placeholder": "Optional"}),
        }

    def __init__(self, *args, manager=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start_date"].initial = timezone.localdate()
        if manager:
            from apps.users.models import EmployeeProfile
            self.fields["employee"] = forms.ModelChoiceField(
                label="Mitarbeiter(in)",
                queryset=EmployeeProfile.objects.select_related("user").filter(user__is_active=True).order_by("short_name"),
            )
            self.order_fields(("employee", "start_date", "end_date", "reason"))

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and start < timezone.localdate():
            self.add_error("start_date", "Das Startdatum darf nicht in der Vergangenheit liegen.")
        if start and end and end < start:
            self.add_error("end_date", "Das Ende darf nicht vor dem Beginn liegen.")
        return cleaned
