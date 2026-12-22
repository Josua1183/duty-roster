from django.contrib import admin
from .models import AbsenceRequest


@admin.register(AbsenceRequest)
class AbsenceRequestAdmin(admin.ModelAdmin):
    list_display = ("employee", "absence_type", "start_date", "end_date", "status", "acknowledged_by_staff", "reason")
    list_filter = ("absence_type", "status")
    search_fields = ("employee__short_name", "reason")
    date_hierarchy = "start_date"
