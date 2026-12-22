from django.urls import path
from . import views

urlpatterns = [
    path("", views.monatsplan_aktuell, name="monatsplan_aktuell"),
    path("<int:year>/<int:month>/", views.monatsplan_ansicht, name="monatsplan_ansicht"),
    path("<int:year>/<int:month>/trigger/", views.trigger_solver_view, name="trigger_solver"),
    path("<int:year>/<int:month>/publish/", views.toggle_publish_view, name="toggle_publish"),
    path("<int:year>/<int:month>/clear/", views.clear_roster_view, name="clear_roster"),
    path("<int:year>/<int:month>/table/", views.roster_table_refresh, name="roster_table_refresh"),
    path("<int:year>/<int:month>/status/", views.roster_status_api, name="roster_status_api"),
    path("<int:year>/<int:month>/shift/save/", views.save_shift_api, name="save_shift_api"),
    path("<int:year>/<int:month>/shift/bulk-save/", views.bulk_save_shifts_api, name="bulk_save_shifts_api"),
    path("<int:year>/<int:month>/shift/swap/", views.swap_shift_api, name="swap_shift_api"),
]
