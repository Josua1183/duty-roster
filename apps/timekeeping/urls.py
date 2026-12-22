from django.urls import path

from . import views

urlpatterns = [
    path("", views.timekeeping_overview, name="timekeeping_overview"),
    path("mitarbeiter/<int:pk>/", views.employee_time_detail, name="employee_time_detail"),
    path("start/", views.clock_in, name="clock_in"),
    path("<int:pk>/pause/start/", views.break_start, name="break_start"),
    path("<int:pk>/pause/ende/", views.break_end, name="break_end"),
    path("<int:pk>/stop/", views.clock_out, name="clock_out"),
    path("eintraege/neu/", views.time_entry_create, name="time_entry_create"),
    path("eintraege/<int:pk>/bearbeiten/", views.time_entry_edit, name="time_entry_edit"),
    path("eintraege/<int:pk>/loeschen/", views.time_entry_delete, name="time_entry_delete"),
]
