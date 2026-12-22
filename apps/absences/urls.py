from django.urls import path
from . import views

urlpatterns = [
    path("", views.absence_list, name="absence_list"),
    path("krankmelden/", views.sick_leave, name="sick_leave"),
    path("<int:pk>/krankmeldung-zur-kenntnis/", views.sick_leave_acknowledge, name="sick_leave_acknowledge"),
    path("<int:pk>/krankmeldung-stornieren/", views.sick_leave_cancel, name="sick_leave_cancel"),
    path("neu/", views.absence_create, name="absence_create"),
    path("<int:pk>/bearbeiten/", views.absence_edit, name="absence_edit"),
    path("<int:pk>/genehmigen/", views.absence_approve, name="absence_approve"),
    path("<int:pk>/ablehnen/", views.absence_reject, name="absence_reject"),
    path("<int:pk>/zurueckziehen/", views.absence_withdraw, name="absence_withdraw"),
    path("<int:pk>/loeschen/", views.absence_delete, name="absence_delete"),
    path("wunschsperren/", views.wish_block_manage, name="wish_block_manage"),
    path("wunschsperren/neu/", views.wish_block_create, name="wish_block_create"),
    path("wunschsperren/<int:pk>/loeschen/", views.wish_block_delete, name="wish_block_delete"),
    path("luecke/<int:pk>/kandidaten/", views.gap_candidates, name="gap_candidates"),
    path("luecke/<int:pk>/schliessen/", views.gap_dismiss, name="gap_dismiss"),
    path("luecke/<int:pk>/intern/<int:employee_pk>/", views.gap_assign_internal, name="gap_assign_internal"),
    path("luecke/<int:pk>/direkt/<int:employee_pk>/", views.gap_assign_direct, name="gap_assign_direct"),
    path("luecke/<int:pk>/anfragen/", views.gap_request_volunteers, name="gap_request_volunteers"),
]
