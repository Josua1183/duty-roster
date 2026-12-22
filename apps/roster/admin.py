from django.contrib import admin
from .models import MonthlyRoster, DailyShiftAssignment


@admin.register(MonthlyRoster)
class MonthlyRosterAdmin(admin.ModelAdmin):
    list_display = ("year", "month", "is_published")
    list_filter = ("is_published", "year", "month")


@admin.register(DailyShiftAssignment)
class DailyShiftAssignmentAdmin(admin.ModelAdmin):
    list_display = ("employee", "date", "slot1", "slot2", "has_m", "is_manually_edited", "roster")
    list_filter = ("has_m", "is_manually_edited", "slot1", "slot2")
    search_fields = ("employee__short_name",)
    date_hierarchy = "date"
