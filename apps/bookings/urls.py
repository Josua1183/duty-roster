from django.urls import path
from . import views

urlpatterns = [
    path("", views.booking_list, name="booking_list"),
    path("jahresplan/", views.booking_year_plan, name="booking_year_plan"),
    path("neu/", views.booking_create, name="booking_create"),
    path("import/", views.booking_month_import, name="booking_month_import"),
    path("<int:pk>/bearbeiten/", views.booking_edit, name="booking_edit"),
    path("<int:pk>/abschliessen/", views.booking_history_review, name="booking_history_review"),
    path("<int:pk>/loeschen/", views.booking_delete, name="booking_delete"),
    path("empfehlung/", views.group_recommendation, name="group_recommendation"),
    path("schnell/", views.booking_quick_create, name="booking_quick_create"),
    path("schnell/gruppen/", views.groups_for_quick_booking, name="groups_for_quick_booking"),
    path("schnell/tag/", views.bookings_for_date, name="bookings_for_date"),
    path("gruppen/", views.group_list, name="group_list"),
    path("gruppen/neu/", views.group_detail, name="group_create"),
    path("gruppen/<int:pk>/", views.group_detail, name="group_detail"),
    path("gruppen/<int:group_pk>/aufenthalte/neu/", views.paststay_create, name="paststay_create"),
    path("gruppen/<int:group_pk>/aufenthalte/<int:pk>/bearbeiten/", views.paststay_edit, name="paststay_edit"),
    path("gruppen/<int:group_pk>/aufenthalte/<int:pk>/loeschen/", views.paststay_delete, name="paststay_delete"),
]
