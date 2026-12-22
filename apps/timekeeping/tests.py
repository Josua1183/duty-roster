from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from apps.absences.models import AbsenceRequest
from apps.common.models import GlobalSettings
from .services import month_summary, year_summary

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.users.models import CustomUser, EmployeeProfile
from .models import TimeBreak, TimeEntry


class TimekeepingTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user("worker@test.local", "password")
        self.profile = EmployeeProfile.objects.create(user=self.user, short_name="Worker")
        self.staff = CustomUser.objects.create_user("staff@test.local", "password", is_staff=True)
        self.staff_profile = EmployeeProfile.objects.create(user=self.staff, short_name="Leitung")

    def test_manual_entry_drawer_is_opt_in_and_keeps_errors_in_the_drawer(self):
        self.client.force_login(self.user)
        url = reverse("time_entry_create")

        regular = self.client.get(url, {"drawer": "1"})
        self.assertEqual(regular.status_code, 200)
        self.assertTemplateUsed(regular, "timekeeping/entry_form.html")

        drawer = self.client.get(url, {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "timekeeping/_entry_form_drawer.html")
        self.assertContains(drawer, 'data-drawer-form')

        invalid = self.client.post(
            f"{url}?drawer=1&next=%2Farbeitszeiten%2F",
            {"clock_in": "not-a-date"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertTemplateUsed(invalid, "timekeeping/_entry_form_drawer.html")
        self.assertContains(invalid, "Anfang Arbeitszeit")

    def test_month_summary_paid_absences_weekdays_balance_and_zero_target(self):
        self.profile.weekly_hours = Decimal("40")
        self.profile.save(update_fields=("weekly_hours",))
        TimeEntry.objects.create(employee=self.profile, clock_in=datetime(2026, 11, 2, 9, tzinfo=ZoneInfo("UTC")),
                                 clock_out=datetime(2026, 11, 2, 17, tzinfo=ZoneInfo("UTC")))
        for kind, first, last in (("U", date(2026, 11, 3), date(2026, 11, 4)),
                                  ("U", date(2026, 11, 4), date(2026, 11, 7)),
                                  ("KR", date(2026, 11, 5), date(2026, 11, 5)),
                                  ("SC", date(2026, 11, 6), date(2026, 11, 6))):
            AbsenceRequest.objects.create(employee=self.profile, absence_type=kind, start_date=first,
                                          end_date=last, status="APPROVED")
        result = month_summary(self.profile, 2026, 11)
        self.assertEqual(result["stamped"], Decimal("8.0"))
        self.assertEqual(result["vacation"], 4)
        self.assertEqual(result["credit"], Decimal("48"))
        self.assertEqual(result["target"], Decimal("168"))
        self.assertEqual(result["worked"], Decimal("56.0"))
        self.assertEqual(result["balance"], Decimal("-112.0"))
        self.assertEqual(result["sick"], 1)
        self.assertEqual(result["school"], 1)
        self.profile.weekly_hours = Decimal("0")
        self.profile.save(update_fields=("weekly_hours",))
        self.assertIsNone(month_summary(self.profile, 2026, 11)["target"])
        self.assertIsNone(month_summary(self.profile, 2026, 11)["balance"])

    def test_employment_period_prorates_target_and_paid_absences(self):
        self.profile.weekly_hours = Decimal("40")
        self.profile.employment_start_date = date(2026, 9, 15)
        self.profile.employment_end_date = date(2026, 9, 20)
        self.profile.save(update_fields=("weekly_hours", "employment_start_date", "employment_end_date"))
        for day in (14, 16, 21):
            TimeEntry.objects.create(
                employee=self.profile,
                clock_in=datetime(2026, 9, day, 9, tzinfo=ZoneInfo("UTC")),
                clock_out=datetime(2026, 9, day, 17, tzinfo=ZoneInfo("UTC")),
            )
        AbsenceRequest.objects.create(
            employee=self.profile, absence_type="U", start_date=date(2026, 9, 10),
            end_date=date(2026, 9, 30), status="APPROVED",
        )

        september = month_summary(self.profile, 2026, 9)
        august = month_summary(self.profile, 2026, 8)
        october = month_summary(self.profile, 2026, 10)

        self.assertEqual(september["target"], Decimal("32"))
        self.assertEqual(september["stamped"], Decimal("8.0"))
        self.assertEqual(september["credit"], Decimal("32"))
        self.assertEqual(september["vacation"], 4)
        for outside_month in (august, october):
            self.assertEqual(outside_month["target"], Decimal("0"))
            self.assertEqual(outside_month["balance"], Decimal("0"))
            self.assertEqual(outside_month["credit"], Decimal("0"))

    def test_global_start_date_prevents_old_month_time_from_creating_a_negative_balance(self):
        settings_object = GlobalSettings.load()
        settings_object.timekeeping_start_date = date(2026, 9, 15)
        settings_object.save(update_fields=["timekeeping_start_date"])
        self.profile.weekly_hours = Decimal("40")
        self.profile.save(update_fields=["weekly_hours"])
        TimeEntry.objects.create(
            employee=self.profile,
            clock_in=datetime(2026, 8, 3, 9, tzinfo=ZoneInfo("UTC")),
            clock_out=datetime(2026, 8, 3, 17, tzinfo=ZoneInfo("UTC")),
        )
        for day in (14, 15):
            TimeEntry.objects.create(
                employee=self.profile,
                clock_in=datetime(2026, 9, day, 9, tzinfo=ZoneInfo("UTC")),
                clock_out=datetime(2026, 9, day, 17, tzinfo=ZoneInfo("UTC")),
            )

        august = month_summary(self.profile, 2026, 8)
        september = month_summary(self.profile, 2026, 9)

        self.assertEqual(august["stamped"], Decimal("0"))
        self.assertEqual(august["target"], Decimal("0"))
        self.assertEqual(august["balance"], Decimal("0"))
        self.assertEqual(september["stamped"], Decimal("8.0"))
        self.assertEqual(september["target"], Decimal("96"))

    def test_employee_start_date_overrides_global_start_date(self):
        settings_object = GlobalSettings.load()
        settings_object.timekeeping_start_date = date(2026, 9, 1)
        settings_object.save(update_fields=["timekeeping_start_date"])
        self.profile.weekly_hours = Decimal("40")
        self.profile.employment_start_date = date(2026, 9, 15)
        self.profile.save(update_fields=["weekly_hours", "employment_start_date"])

        september = month_summary(self.profile, 2026, 9)

        self.assertEqual(september["target"], Decimal("96"))
        self.assertFalse(september["outside_employment"])

    def test_weekly_hours_change_prorates_month_and_does_not_change_past_months(self):
        self.profile.weekly_hours = Decimal("40")
        self.profile.save(update_fields=("weekly_hours",))
        self.profile.hours_changes.create(effective_from=date(2026, 9, 15), weekly_hours=Decimal("20"))
        AbsenceRequest.objects.create(
            employee=self.profile, absence_type="U", start_date=date(2026, 9, 1),
            end_date=date(2026, 9, 30), status="APPROVED",
        )

        september = month_summary(self.profile, 2026, 9)
        august = month_summary(self.profile, 2026, 8)
        october = month_summary(self.profile, 2026, 10)

        self.assertEqual(september["target"], Decimal("128"))
        self.assertEqual(september["credit"], Decimal("128"))
        self.assertEqual(september["vacation"], 22)
        self.assertEqual(august["target"], Decimal("168"))
        self.assertEqual(october["target"], Decimal("88"))

    def test_external_work_day_keeps_normal_month_and_year_stamped_hours(self):
        from apps.roster.models import DailyShiftAssignment, MonthlyRoster

        self.profile.weekly_hours = Decimal("40")
        self.profile.save(update_fields=("weekly_hours",))
        work_date = date(2026, 11, 2)
        roster = MonthlyRoster.objects.create(year=2026, month=11, status="READY")
        DailyShiftAssignment.objects.create(
            roster=roster, employee=self.profile, date=work_date, slot1="A", slot2="P",
        )
        TimeEntry.objects.create(
            employee=self.profile,
            clock_in=datetime(2026, 11, 2, 9, tzinfo=ZoneInfo("UTC")),
            clock_out=datetime(2026, 11, 2, 17, tzinfo=ZoneInfo("UTC")),
        )

        month = month_summary(self.profile, 2026, 11)
        _months, year = year_summary(self.profile, 2026)
        self.assertEqual(month["stamped"], Decimal("8.0"))
        self.assertEqual(month["worked"], Decimal("8.0"))
        self.assertEqual(year["stamped"], Decimal("8.0"))

    def test_staff_employee_detail_and_employee_is_forbidden(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_time_detail", args=[self.profile.pk]), {"year": 2026, "month": 11})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Gesamt 2026")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("employee_time_detail", args=[self.profile.pk])).status_code, 302)

    def test_staff_employee_time_detail_has_back_link_and_month_anchor_navigation(self):
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("employee_time_detail", args=[self.profile.pk]),
            {"year": 2026, "month": 11},
        )

        self.assertContains(response, f'href="{reverse("timekeeping_overview")}">← Alle Arbeitszeiten</a>')
        self.assertContains(response, f"?employee={self.profile.pk}&amp;next=")
        self.assertContains(response, f"?drawer=1&amp;employee={self.profile.pk}&amp;next=")
        self.assertContains(response, 'id="monatsdetails"')
        self.assertContains(response, 'href="?year=2026&amp;month=1#monatsdetails"')
        self.assertContains(response, 'hx-swap="innerHTML show:#monatsdetails:top"')

    def test_staff_manual_entry_preselects_employee_and_returns_to_employee_details(self):
        self.client.force_login(self.staff)
        detail_url = f'{reverse("employee_time_detail", args=[self.profile.pk])}?year=2026&month=11'
        create_url = reverse("time_entry_create")
        query = urlencode({"drawer": "1", "employee": self.profile.pk, "next": detail_url})

        form_response = self.client.get(f"{create_url}?{query}", HTTP_HX_REQUEST="true")

        self.assertEqual(form_response.status_code, 200)
        self.assertEqual(str(form_response.context["form"]["employee"].value()), str(self.profile.pk))

        response = self.client.post(
            f"{create_url}?{query}",
            {
                "employee": self.profile.pk,
                "clock_in": "2026-11-20T09:00",
                "clock_out": "2026-11-20T17:00",
                "break_minutes": "0",
            },
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], detail_url)
        self.assertTrue(TimeEntry.objects.filter(employee=self.profile).exists())

    def test_one_click_start_stop_and_double_clock_in_protection(self):
        self.client.force_login(self.user)
        self.client.post(reverse("clock_in"))
        entry = TimeEntry.objects.get(employee=self.profile)
        self.assertIsNone(entry.clock_out)
        self.client.post(reverse("clock_in"))
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile).count(), 1)
        entry.clock_in = timezone.now() - timedelta(minutes=5)
        entry.save(update_fields=("clock_in",))
        self.client.post(reverse("clock_out", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertIsNotNone(entry.clock_out)

    def test_zero_minute_shift_is_never_saved(self):
        self.client.force_login(self.user)
        self.client.post(reverse("clock_in"))
        entry = TimeEntry.objects.get(employee=self.profile)
        self.client.post(reverse("clock_out", args=[entry.pk]))
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile).count(), 0)

        response = self.client.post(reverse("time_entry_create"), {
            "clock_in": "2026-11-20T09:00",
            "clock_out": "2026-11-20T09:00",
            "break_minutes": "0",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TimeEntry.objects.count(), 0)

        response = self.client.post(reverse("time_entry_create"), {
            "clock_in": "2026-11-20T09:00",
            "clock_out": "2026-11-20T09:30",
            "break_minutes": "30",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TimeEntry.objects.count(), 0)

    def test_clock_actions_support_htmx_with_toast_and_summary_oob(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("clock_in"), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="clock-card"')
        self.assertIn("app:toast", response["HX-Trigger"])
        entry = TimeEntry.objects.get(employee=self.profile)
        response = self.client.post(reverse("clock_out", args=[entry.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bereit für deinen Dienst?")

    def test_clock_overview_htmx_includes_summary_oob(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("clock_in"), {"show_summary": "1"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, 'id="timekeeping-summary"')
        self.assertContains(response, 'hx-swap-oob="true"')

    def test_htmx_full_clock_cycle_and_restart(self):
        self.client.force_login(self.user)
        start = reverse("clock_in")
        response = self.client.post(start, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        entry = TimeEntry.objects.get(employee=self.profile)

        response = self.client.post(reverse("break_start", args=[entry.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Weiterarbeiten")
        self.assertEqual(TimeBreak.objects.filter(time_entry=entry, ended_at__isnull=True).count(), 1)

        response = self.client.post(reverse("break_end", args=[entry.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Feierabend machen")
        self.assertEqual(TimeBreak.objects.filter(time_entry=entry, ended_at__isnull=True).count(), 0)

        clock_out = (timezone.localtime(entry.clock_in) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("clock_out", args=[entry.pk]), {"clock_out": clock_out}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        entry.refresh_from_db()
        self.assertIsNotNone(entry.clock_out)

        response = self.client.post(start, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile, clock_out__isnull=True).count(), 1)
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile).count(), 2)

    def test_invalid_htmx_clock_out_returns_422_partial_and_error_toast(self):
        self.client.force_login(self.user)
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=timezone.now())
        response = self.client.post(
            reverse("clock_out", args=[entry.pk]),
            {"clock_out": "not-a-datetime"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, 'id="clock-card"', status_code=422)
        self.assertContains(response, 'role="alert"', status_code=422)
        self.assertIn('"type": "error"', response["HX-Trigger"])
        entry.refresh_from_db()
        self.assertIsNone(entry.clock_out)

    def test_duplicate_htmx_clock_requests_are_idempotently_rejected(self):
        self.client.force_login(self.user)
        start_url = reverse("clock_in")
        self.assertEqual(self.client.post(start_url, HTTP_HX_REQUEST="true").status_code, 200)
        duplicate_start = self.client.post(start_url, HTTP_HX_REQUEST="true")
        self.assertEqual(duplicate_start.status_code, 409)
        entry = TimeEntry.objects.get(employee=self.profile)

        clock_out = (timezone.localtime(entry.clock_in) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M")
        stop_url = reverse("clock_out", args=[entry.pk])
        self.assertEqual(self.client.post(stop_url, {"clock_out": clock_out}, HTTP_HX_REQUEST="true").status_code, 200)
        duplicate_stop = self.client.post(stop_url, {"clock_out": clock_out}, HTTP_HX_REQUEST="true")
        self.assertEqual(duplicate_stop.status_code, 409)
        self.assertIn('"type": "error"', duplicate_stop["HX-Trigger"])
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile).count(), 1)

    def test_same_minute_clock_out_is_not_rejected_by_minute_rounding(self):
        self.client.force_login(self.user)
        now = timezone.localtime(timezone.now()).replace(second=0, microsecond=0)
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=now)
        response = self.client.post(
            reverse("clock_out", args=[entry.pk]),
            {"clock_out": (now + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        entry.refresh_from_db()
        self.assertGreater(entry.clock_out, entry.clock_in)

    def test_clock_card_forms_have_htmx_duplicate_click_guard_and_summary_context(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("timekeeping_overview"))
        self.assertContains(response, 'hx-disabled-elt="find button"')
        self.assertContains(response, 'name="show_summary" value="1"')
        self.assertContains(response, 'hx-headers=')

    def test_previous_day_open_entry_warns_and_can_be_corrected(self):
        self.client.force_login(self.user)
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=timezone.now() - timedelta(days=1))
        response = self.client.get(reverse("timekeeping_overview"))
        self.assertContains(response, "vergessene Endzeit")
        clock_out = timezone.localtime(entry.clock_in + timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M")
        self.client.post(reverse("clock_out", args=[entry.pk]), {"clock_out": clock_out})
        entry.refresh_from_db()
        self.assertIsNotNone(entry.clock_out)

    def test_staff_with_profile_can_clock_in_and_see_all_employee_entries(self):
        colleague_user = CustomUser.objects.create_user("colleague@test.local", "password")
        colleague = EmployeeProfile.objects.create(user=colleague_user, short_name="Kollegin")
        TimeEntry.objects.create(employee=colleague, clock_in=timezone.now() - timedelta(hours=4), clock_out=timezone.now() - timedelta(hours=1))

        self.client.force_login(self.staff)
        response = self.client.post(reverse("clock_in"))

        self.assertRedirects(response, reverse("timekeeping_overview"))
        self.assertTrue(TimeEntry.objects.filter(employee=self.staff_profile, clock_out__isnull=True).exists())
        response = self.client.get(reverse("timekeeping_overview"))
        self.assertContains(response, "Arbeitszeiten aller Mitarbeitenden")
        self.assertContains(response, "Leitung")
        self.assertContains(response, "Kollegin")

    def test_regular_employee_can_manually_add_only_their_own_time(self):
        colleague_user = CustomUser.objects.create_user("colleague@test.local", "password")
        colleague = EmployeeProfile.objects.create(user=colleague_user, short_name="Kollegin")
        self.client.force_login(self.user)
        response = self.client.post(reverse("time_entry_create"), {
            "clock_in": "2026-11-20T09:00",
            "clock_out": "2026-11-20T17:00",
            "note": "Nachgetragen",
            "employee": colleague.pk,
        })
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry = TimeEntry.objects.get()
        self.assertEqual(entry.employee, self.profile)
        self.assertEqual(entry.note, "Nachgetragen")

    def test_manual_create_and_edit_roundtrip_preserves_break_minutes(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("time_entry_create"), {
            "clock_in": "2026-11-20T09:00", "clock_out": "2026-11-20T17:00",
            "break_minutes": "20", "note": "Nachtrag mit Pause",
        })
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry = TimeEntry.objects.get(employee=self.profile)
        entry.refresh_from_db()
        pause = TimeBreak.objects.get(time_entry=entry)
        self.assertEqual(pause.duration_seconds(), 20 * 60)

        response = self.client.post(reverse("time_entry_edit", args=[entry.pk]), {
            "clock_in": "2026-11-20T09:00", "clock_out": "2026-11-20T17:00",
            "break_minutes": "20", "note": "Bearbeitet",
        })
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry.refresh_from_db()
        pause.refresh_from_db()
        self.assertEqual(entry.note, "Bearbeitet")
        self.assertEqual(pause.duration_seconds(), 20 * 60)

    def test_previous_day_correction_keeps_existing_break(self):
        self.client.force_login(self.user)
        start = timezone.now() - timedelta(days=1, hours=8)
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=start)
        pause = TimeBreak.objects.create(time_entry=entry, started_at=start + timedelta(hours=2), ended_at=start + timedelta(hours=2, minutes=20))
        clock_out = timezone.localtime(start + timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("clock_out", args=[entry.pk]), {"clock_out": clock_out})
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry.refresh_from_db()
        pause.refresh_from_db()
        self.assertEqual(pause.duration_seconds(), 20 * 60)
        self.assertEqual(entry.break_seconds, 20 * 60)

    def test_employee_can_edit_own_entry_and_manual_break_but_not_colleagues(self):
        colleague_user = CustomUser.objects.create_user("colleague@test.local", "password")
        colleague = EmployeeProfile.objects.create(user=colleague_user, short_name="Kollegin")
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=timezone.make_aware(timezone.datetime(2026, 11, 20, 9, 0)), clock_out=timezone.make_aware(timezone.datetime(2026, 11, 20, 17, 0)))
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("timekeeping_overview"), {"year": 2026, "month": 11}), reverse("time_entry_edit", args=[entry.pk]))
        response = self.client.post(reverse("time_entry_edit", args=[entry.pk]), {
            "clock_in": "2026-11-20T09:00", "clock_out": "2026-11-20T17:00",
            "break_minutes": "30", "note": "",
        })
        self.assertRedirects(response, reverse("timekeeping_overview"))
        pause = TimeBreak.objects.get(time_entry=entry)
        self.assertEqual(pause.duration_seconds(), 1800)
        self.assertEqual(entry.hours_worked, 7.5)
        foreign_entry = TimeEntry.objects.create(employee=colleague, clock_in=timezone.now())
        self.assertEqual(self.client.get(reverse("time_entry_edit", args=[foreign_entry.pk])).status_code, 404)

    def test_staff_can_correct_and_month_view_sums_split_shifts(self):
        now = timezone.now()
        TimeEntry.objects.create(employee=self.profile, clock_in=now - timedelta(hours=8), clock_out=now - timedelta(hours=5))
        TimeEntry.objects.create(employee=self.profile, clock_in=now - timedelta(hours=4), clock_out=now - timedelta(hours=2))
        self.client.force_login(self.user)
        response = self.client.get(reverse("timekeeping_overview"), {"year": now.year, "month": now.month})
        self.assertContains(response, "5,00 h")
        entry = TimeEntry.objects.first()
        self.client.force_login(self.staff)
        response = self.client.post(reverse("time_entry_edit", args=[entry.pk]), {
            "employee": self.profile.pk,
            "clock_in": timezone.localtime(entry.clock_in).strftime("%Y-%m-%dT%H:%M"),
            "clock_out": timezone.localtime(entry.clock_in + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M"),
            "note": "korrigiert",
        })
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry.refresh_from_db()
        self.assertEqual(entry.note, "korrigiert")

    def test_pause_is_recorded_on_the_same_entry_and_excluded_from_working_time(self):
        self.client.force_login(self.user)
        entry = TimeEntry.objects.create(employee=self.profile, clock_in=timezone.now() - timedelta(hours=2))

        response = self.client.post(reverse("break_start", args=[entry.pk]))
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry.refresh_from_db()
        self.assertIsNone(entry.clock_out)
        self.assertIsNotNone(entry.active_break)
        pause = TimeBreak.objects.get(time_entry=entry)
        pause.started_at = timezone.now() - timedelta(minutes=30)
        pause.save(update_fields=("started_at",))
        self.assertContains(self.client.get(reverse("timekeeping_overview")), "Weiterarbeiten")

        response = self.client.post(reverse("break_end", args=[entry.pk]))
        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry.refresh_from_db()
        self.assertIsNone(entry.clock_out)
        self.assertIsNone(entry.active_break)
        self.assertEqual(TimeEntry.objects.filter(employee=self.profile).count(), 1)
        self.assertLess(entry.hours_worked, 1.75)

    def test_staff_employee_detail_link_preserves_anchor(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("timekeeping_overview"), {"employee": self.profile.pk})
        self.assertContains(response, 'id="employee-times"')
        self.assertContains(response, reverse("employee_time_detail", args=[self.profile.pk]))

    def test_staff_totals_sort_by_hours_and_preserve_month_filter(self):
        colleague_user = CustomUser.objects.create_user("hours-colleague@test.local", "password")
        colleague = EmployeeProfile.objects.create(user=colleague_user, short_name="A-Colleague")
        now = timezone.localtime()
        TimeEntry.objects.create(employee=self.profile, clock_in=now - timedelta(hours=2), clock_out=now - timedelta(hours=1))
        TimeEntry.objects.create(employee=colleague, clock_in=now - timedelta(hours=8), clock_out=now - timedelta(hours=1))
        self.client.force_login(self.staff)
        response = self.client.get(reverse("timekeeping_overview"), {"year": now.year, "month": now.month, "sort": "hours", "dir": "desc"})
        self.assertEqual(response.context["staff_totals"][0]["employee"], colleague)
        self.assertEqual(response.context["sort_key"], "hours")
        self.assertContains(response, "year=")
        self.assertContains(response, "sort=employee")
        self.assertContains(response, "year=")

    def test_regular_overview_renders_kpis_and_separate_summary_tables(self):
        now = timezone.localtime()
        TimeEntry.objects.create(
            employee=self.profile,
            clock_in=now - timedelta(hours=2),
            clock_out=now - timedelta(hours=1),
            note="Testnotiz",
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("timekeeping_overview"), {"year": now.year, "month": now.month})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="clock-card"')
        self.assertContains(response, 'id="timekeeping-summary"')
        self.assertContains(response, "Monat Ist inkl. Gutschrift")
        self.assertContains(response, "Monats-Soll &amp; Saldo")
        self.assertContains(response, "Bisheriger Jahres-Saldo")
        self.assertContains(response, "Urlaubstage Rest / Gesamt")
        self.assertContains(response, "Tagessummen")
        self.assertContains(response, "Einzeleinträge")
        self.assertContains(response, "Pause")
        self.assertContains(response, "Gutschrift / Status")
        self.assertContains(response, "Testnotiz")
        self.assertContains(response, "data-drawer-trigger")
        self.assertContains(response, "lg:grid-cols-12")
        self.assertEqual(response.context["month_summary_data"]["stamped"], Decimal("1.0"))

    def test_simple_mode_keeps_its_dedicated_overview(self):
        self.profile.simple_mode = True
        self.profile.save(update_fields=("simple_mode",))
        self.client.force_login(self.user)

        response = self.client.get(reverse("timekeeping_overview"))

        self.assertTemplateUsed(response, "timekeeping/simple_overview.html")
        self.assertContains(response, "In diesem Monat gestempelt")
        self.assertNotContains(response, "Monat Ist inkl. Gutschrift")

    def test_simple_mode_clock_action_does_not_render_desktop_summary_oob(self):
        self.profile.simple_mode = True
        self.profile.save(update_fields=("simple_mode",))
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("clock_in"),
            {"show_summary": "1"},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="clock-card"')
        self.assertNotContains(response, 'id="timekeeping-summary"')

    def test_staff_team_rows_show_role_and_open_shift_badges(self):
        colleague_user = CustomUser.objects.create_user("open-colleague@test.local", "password")
        colleague = EmployeeProfile.objects.create(
            user=colleague_user,
            short_name="Offene Kollegin",
            role_type="PART_TIME",
        )
        TimeEntry.objects.create(employee=colleague, clock_in=timezone.now() - timedelta(hours=2))
        self.client.force_login(self.staff)

        response = self.client.get(reverse("timekeeping_overview"))

        self.assertContains(response, "Rolle")
        self.assertContains(response, "Teilzeit (z.B. Halbtags)")
        self.assertContains(response, "Offene Kollegin")
        self.assertContains(response, "Offener Eintrag")
        self.assertContains(response, 'class="cursor-pointer')
        self.assertContains(response, reverse("employee_time_detail", args=[colleague.pk]))

    def test_employee_detail_highlights_month_and_styles_signed_balances(self):
        now = timezone.localtime()
        self.profile.weekly_hours = Decimal("40")
        self.profile.save(update_fields=("weekly_hours",))
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        TimeEntry.objects.create(
            employee=self.profile,
            clock_in=month_start,
            clock_out=month_start + timedelta(hours=200),
            note="Überstunden",
        )
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("employee_time_detail", args=[self.profile.pk]),
            {"year": now.year, "month": now.month},
        )

        self.assertContains(response, "tabular-nums")
        self.assertContains(response, 'aria-current="true"')
        self.assertContains(response, "+")
        self.assertContains(response, "Einzeleinträge")
        self.assertContains(response, "Notiz")
        self.assertContains(response, "Überstunden")
        self.assertContains(response, "hx-get=")
        self.assertContains(response, "Gesamt")
