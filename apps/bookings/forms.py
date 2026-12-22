from django import forms
from .models import Booking, BookingLink, GroupProfile, PastStay
from django.forms import inlineformset_factory
from urllib.parse import urlsplit


class BookingLinkForm(forms.ModelForm):
    class Meta:
        model = BookingLink
        fields = ("title", "url")

    def clean_url(self):
        url = self.cleaned_data["url"]
        if urlsplit(url).scheme.lower() not in {"http", "https"}:
            raise forms.ValidationError("Die URL muss mit http:// oder https:// beginnen.")
        return url


class BookingLinkFormSet(forms.BaseInlineFormSet):
    def get_default_prefix(self):
        return "links"


BookingLinkFormSet = inlineformset_factory(
    Booking, BookingLink, form=BookingLinkForm, formset=BookingLinkFormSet,
    extra=1, can_delete=True, max_num=100, fk_name="booking",
)


class CommaSeparatedAliasesField(forms.CharField):
    def to_python(self, value):
        value = super().to_python(value)
        return [part.strip() for part in value.split(",") if part.strip()]

    def prepare_value(self, value):
        if isinstance(value, (list, tuple)):
            return ", ".join(value)
        return value


class GroupProfileForm(forms.ModelForm):
    aliases = CommaSeparatedAliasesField(label="Aliase (kommagetrennt)", required=False, widget=forms.TextInput(attrs={"placeholder": "Jugendgruppe Nord, Jugendgruppe"}))
    class Meta:
        model = GroupProfile
        fields = ("name", "aliases", "general_notes")


class BookingForm(forms.ModelForm):
    arrival_meal = forms.ChoiceField(choices=[("", "— Keine Angabe —"), *Booking._meta.get_field("arrival_meal").choices], required=False, label="Anreise zum")
    departure_meal = forms.ChoiceField(choices=[("", "— Keine Angabe —"), *Booking._meta.get_field("departure_meal").choices], required=False, label="Abreise nach")

    class Meta:
        model = Booking
        fields = ("group_profile", "custom_name", "start_date", "end_date", "guest_count", "use_historical_recommendation", "arrival_meal", "departure_meal", "info_text")
        labels = {"group_profile": "Gruppe"}
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "guest_count": forms.NumberInput(attrs={"min": 0}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["custom_name"].required = False

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "Das Ende darf nicht vor dem Beginn liegen.")
        group = cleaned.get("group_profile")
        if not (cleaned.get("custom_name") or "").strip():
            cleaned["custom_name"] = group.name if group else "Freizeit"
        return cleaned


class PastStayForm(forms.ModelForm):
    arrival_meal = forms.ChoiceField(choices=[("", "— Keine Angabe —"), *PastStay._meta.get_field("arrival_meal").choices], required=False, label="Anreise zu")
    departure_meal = forms.ChoiceField(choices=[("", "— Keine Angabe —"), *PastStay._meta.get_field("departure_meal").choices], required=False, label="Abreise nach")

    class Meta:
        model = PastStay
        fields = ("year", "guest_count", "k_count", "s_count", "h_count", "arrival_meal", "departure_meal", "stay_notes")
        widgets = {field: forms.NumberInput(attrs={"min": 0}) for field in ("year", "guest_count", "k_count", "s_count", "h_count")}


class BookingHistoryForm(PastStayForm):
    group_name = forms.CharField(label="Gruppe", max_length=100)
