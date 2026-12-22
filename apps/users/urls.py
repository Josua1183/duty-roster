from django.urls import path
from . import views

urlpatterns = [
    path('', views.login_view, name='login'),
    path('login/', views.login_view, name='login_redirect'),
    path('logout/', views.logout_view, name='logout'),
    path('home/', views.home_view, name='home'),
    path('profil/', views.profile_view, name='profile'),
    path('profil/ansicht-wechseln/', views.toggle_simple_mode, name='simple_mode_toggle'),
    path('passwort/aendern/', views.CustomPasswordChangeView.as_view(), name='password_change'),
    path('verfuegbarkeit/', views.availability_periods_view, name='availability_periods'),
    path('verwaltung/anwesenheiten/', views.availability_overview, name='availability_overview'),
    path('verwaltung/anwesenheiten/neu/', views.availability_period_create, name='availability_period_create'),
    path('verwaltung/anwesenheiten/<int:pk>/zeitraum/<int:period_index>/loeschen/', views.availability_period_delete, name='availability_period_delete'),
    path('verwaltung/team/', views.employee_list, name='employee_list'),
    path('verwaltung/team/neu/', views.employee_create, name='employee_create'),
    path('verwaltung/team/import/', views.employee_import, name='employee_import'),
    path('verwaltung/team/einladungen/alle/', views.employee_resend_all_invitations, name='employee_resend_all_invitations'),
    path('verwaltung/team/<int:pk>/stunden-aenderungen/<int:change_pk>/loeschen/', views.weekly_hours_change_delete, name='weekly_hours_change_delete'),
    path('verwaltung/team/<int:pk>/', views.employee_detail, name='employee_detail'),
    path('verwaltung/team/<int:pk>/bearbeiten/', views.employee_edit, name='employee_edit'),
    path('verwaltung/team/<int:pk>/aktiv/', views.employee_toggle_active, name='employee_toggle_active'),
    path('verwaltung/team/<int:pk>/loeschen/', views.employee_delete, name='employee_delete'),
    path('verwaltung/team/<int:pk>/einladung/', views.employee_resend_invitation, name='employee_resend_invitation'),
    path('einladung/<uidb64>/<token>/', views.InvitationConfirmView.as_view(), name='invitation_confirm'),
    path(
        'password-reset/',
        views.CustomPasswordResetView.as_view(),
        name='password_reset'
    ),
    path(
        'password-reset/done/',
        views.CustomPasswordResetDoneView.as_view(),
        name='password_reset_done'
    ),
    path(
        'password-reset-confirm/<uidb64>/<token>/',
        views.CustomPasswordResetConfirmView.as_view(),
        name='password_reset_confirm'
    ),
    path(
        'password-reset-complete/',
        views.CustomPasswordResetCompleteView.as_view(),
        name='password_reset_complete'
    ),
]
