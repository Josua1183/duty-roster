from datetime import datetime, timedelta

from django import forms
from django.utils import timezone

from .models import TimeBreak, TimeEntry


class TimeEntryForm(forms.ModelForm):
    break_minutes = forms.IntegerField(label="Länge der Pause (Minuten)", min_value=0, required=False, initial=0)

    class Meta:
        model = TimeEntry
        fields = ("employee", "clock_in", "clock_out", "note")
        labels = {
            "employee": "Mitarbeiter",
            "clock_in": "Anfang Arbeitszeit",
            "clock_out": "Ende Arbeitszeit",
            "note": "Notiz",
        }
        widgets = {
            "clock_in": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "clock_out": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        if employee is not None:
            self.fields.pop("employee")
        for field in ("clock_in", "clock_out"):
            self.fields[field].input_formats = ("%Y-%m-%dT%H:%M",)
        if not (self.instance and self.instance.pk and self.instance.clock_out is None):
            self.fields["clock_out"].required = True
        if self.instance and self.instance.pk:
            for field in ("clock_in", "clock_out"):
                value = getattr(self.instance, field)
                if value:
                    self.initial[field] = timezone.localtime(value).strftime("%Y-%m-%dT%H:%M")
            self.initial["break_minutes"] = round(self.instance.break_seconds / 60)
        order = [f for f in ("employee", "clock_in", "clock_out", "break_minutes", "note") if f in self.fields]
        self.order_fields(order)

    def clean(self):
        cleaned = super().clean()
        clock_in, clock_out = cleaned.get("clock_in"), cleaned.get("clock_out")
        break_minutes = cleaned.get("break_minutes") or 0
        if clock_in and clock_out:
            total_seconds = (clock_out - clock_in).total_seconds()
            if total_seconds <= 0:
                self.add_error("clock_out", "Die Endzeit muss nach der Startzeit liegen.")
            elif total_seconds < 60:
                self.add_error("clock_out", "Eine Schicht von 0 Minuten wird nicht gespeichert.")
            elif break_minutes * 60 >= total_seconds:
                self.add_error("break_minutes", "Die Pause muss kürzer als die Arbeitszeit sein.")
        return cleaned

    def save(self, commit=True):
        entry = super().save(commit=commit)
        if commit:
            self._save_break(entry)
        return entry

    def _save_break(self, entry):
        break_minutes = self.cleaned_data.get("break_minutes") or 0
        if "break_minutes" in self.changed_data or not entry.breaks.exists():
            entry.breaks.all().delete()
            if break_minutes > 0:
                TimeBreak.objects.create(
                    time_entry=entry,
                    started_at=entry.clock_in,
                    ended_at=entry.clock_in + timedelta(minutes=break_minutes),
                )

    def save_m2m(self):
        super().save_m2m()
        self._save_break(self.instance)

    def _save_m2m(self):
        super()._save_m2m()
        self._save_break(self.instance)


class SimpleTimeEntryForm(forms.Form):
    entry_date = forms.DateField(
        label="Datum",
        initial=timezone.localdate,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
    )
    start_time = forms.TimeField(
        label="Start-Uhrzeit",
        widget=forms.TimeInput(attrs={"type": "time", "class": "form-input"}, format="%H:%M"),
        input_formats=("%H:%M",),
    )
    end_time = forms.TimeField(
        label="End-Uhrzeit",
        widget=forms.TimeInput(attrs={"type": "time", "class": "form-input"}, format="%H:%M"),
        input_formats=("%H:%M",),
    )
    break_minutes = forms.IntegerField(
        label="Pause in Minuten (optional)", min_value=0, required=False,
        widget=forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
    )

    def clean(self):
        cleaned = super().clean()
        entry_date = cleaned.get("entry_date")
        start_time = cleaned.get("start_time")
        end_time = cleaned.get("end_time")
        break_minutes = cleaned.get("break_minutes") or 0
        if entry_date and start_time and end_time:
            start = datetime.combine(entry_date, start_time)
            end = datetime.combine(entry_date, end_time)
            duration_seconds = (end - start).total_seconds()
            if duration_seconds <= 0:
                self.add_error("end_time", "Die Endzeit muss nach der Startzeit liegen.")
            elif break_minutes * 60 >= duration_seconds:
                self.add_error("break_minutes", "Die Pause muss kürzer als die Arbeitszeit sein.")
        return cleaned

    def save(self, employee):
        entry_date = self.cleaned_data["entry_date"]
        start = timezone.make_aware(datetime.combine(entry_date, self.cleaned_data["start_time"]))
        end = timezone.make_aware(datetime.combine(entry_date, self.cleaned_data["end_time"]))
        entry = TimeEntry.objects.create(employee=employee, clock_in=start, clock_out=end)
        break_minutes = self.cleaned_data.get("break_minutes") or 0
        if break_minutes:
            TimeBreak.objects.create(
                time_entry=entry,
                started_at=start,
                ended_at=start + timedelta(minutes=break_minutes),
            )
        return entry


class ClockOutForm(forms.ModelForm):
    class Meta:
        model = TimeEntry
        fields = ("clock_out", "note")
        widgets = {
            "clock_out": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["clock_out"].required = False
        self.fields["clock_out"].input_formats = ("%Y-%m-%dT%H:%M",)
        if self.instance and self.instance.clock_out:
            self.initial["clock_out"] = timezone.localtime(self.instance.clock_out).strftime("%Y-%m-%dT%H:%M")

    def clean_clock_out(self):
        clock_out = self.cleaned_data["clock_out"]
        if clock_out and clock_out <= self.instance.clock_in:
            raise forms.ValidationError("Die Endzeit muss nach der Startzeit liegen.")
        return clock_out
