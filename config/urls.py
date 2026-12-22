"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
"""
from django.contrib import admin
from django.urls import path, include
from apps.absences import views as absence_views
from apps.common import views as common_views

urlpatterns = [
    path('manifest.webmanifest', common_views.pwa_manifest, name='pwa_manifest'),
    path('sw.js', common_views.service_worker, name='service_worker'),
    path('push/subscribe/', common_views.push_subscribe, name='push_subscribe'),
    path('push/unsubscribe/', common_views.push_unsubscribe, name='push_unsubscribe'),
    path('push/test/', common_views.push_test, name='push_test'),
    path('datenschutz/', common_views.privacy, name='privacy'),
    path('verwaltung/einstellungen/', common_views.global_settings, name='global_settings'),
    path('admin/', admin.site.urls),
    path('', include('apps.users.urls')),
    path('dienstplan/', include('apps.roster.urls')),
    path('wuensche/', absence_views.absence_board, name='absence_board'),
    path('absences/krankmelden/', absence_views.sick_leave, name='sick_leave'),
    path('verwaltung/buchungen/', include('apps.bookings.urls')),
    path('arbeitszeiten/', include('apps.timekeeping.urls')),
    path('verwaltung/abwesenheiten/', include('apps.absences.urls')),
    path('ersatzanfragen/<int:pk>/antworten/', absence_views.replacement_respond, name='replacement_respond'),
    path('anfrage/<uuid:token>/', absence_views.replacement_magic, name='replacement_magic'),
    path('dienstplan/<int:year>/<int:month>/offen-anfragen/', absence_views.uncovered_request_create, name='uncovered_request_create'),
]
