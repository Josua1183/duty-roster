from django.contrib import admin
from .models import GroupProfile, PastStay, Booking


@admin.register(GroupProfile)
class GroupProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "general_notes")
    search_fields = ("name", "aliases")


@admin.register(PastStay)
class PastStayAdmin(admin.ModelAdmin):
    list_display = ("group", "year", "guest_count", "k_count", "s_count", "arrival_meal", "departure_meal")
    list_filter = ("year", "arrival_meal", "departure_meal")
    search_fields = ("group__name", "stay_notes")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("custom_name", "group_profile", "start_date", "end_date", "guest_count", "arrival_meal", "departure_meal")
    list_filter = ("arrival_meal", "departure_meal")
    search_fields = ("custom_name", "info_text")
    date_hierarchy = "start_date"
