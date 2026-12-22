from django.contrib import admin
from .models import TimeBreak, TimeEntry


@admin.register(TimeEntry)
class TimeEntryAdmin(admin.ModelAdmin):
    list_display = ("employee", "clock_in", "clock_out", "note", "get_hours_worked")
    list_filter = ("employee",)
    search_fields = ("employee__short_name", "note")
    date_hierarchy = "clock_in"

    def get_hours_worked(self, obj):
        return obj.hours_worked
    get_hours_worked.short_description = "Arbeitsstunden"


@admin.register(TimeBreak)
class TimeBreakAdmin(admin.ModelAdmin):
    list_display = ("time_entry", "started_at", "ended_at")
    list_filter = ("time_entry__employee",)
