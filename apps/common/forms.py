from django import forms

from .models import GlobalSettings, SchoolHoliday


class GlobalSettingsForm(forms.ModelForm):
    class Meta:
        model = GlobalSettings
        fields = (
            "timekeeping_start_date", "default_weekly_hours", "default_annual_vacation_days",
            "default_max_days_month", "default_max_consecutive_days",
        )
        widgets = {
            "timekeeping_start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-input"}),
            "default_weekly_hours": forms.NumberInput(attrs={"min": 0, "step": "0.01", "class": "form-input"}),
            "default_annual_vacation_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "default_max_days_month": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
            "default_max_consecutive_days": forms.NumberInput(attrs={"min": 0, "class": "form-input"}),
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