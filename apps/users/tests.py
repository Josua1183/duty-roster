from django.test import TestCase

# Create your tests here
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.absences.models import AbsenceRequest
from apps.bookings.models import Booking, GroupProfile
from apps.users.models import CustomUser, EmployeeProfile


class TeamImportTests(TestCase):
    def setUp(self):
        import json
        self.staff = CustomUser.objects.create_user("import-staff@test.local", "password", is_staff=True)
        self.worker = CustomUser.objects.create_user("import-worker@test.local", "password")
        self.client.force_login(self.staff)
        self.url = reverse("employee_import")
        self.person = {"short_name": "Mia", "email": "mia-import@test.local", "role_type": "FSJ"}
        self.payload = json.dumps([self.person])

    def test_staff_protection(self):
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_markdown_parser_and_invalid_fields(self):
        from apps.users.views import _parse_team_import
        import json
        self.assertEqual(_parse_team_import("```json\\n" + json.dumps([self.person]) + "\\n```" )[0]["email"], self.person["email"])
        for change in ({"role_type": "NOPE"}, {"email": "bad"}, {"skills": ["NOPE"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                _parse_team_import(json.dumps([{**self.person, **change}]))

    def test_existing_email_is_locked_and_unselected(self):
        import json
        existing = {**self.person, "email": self.worker.email}
        response = self.client.post(self.url, {"action": "preview", "json_text": json.dumps([existing])})
        self.assertEqual(response.status_code, 200)
        row = response.context["rows"][0]
        self.assertTrue(row["duplicate"])
        self.assertFalse(row["selected"])
        self.assertContains(response, "E-Mail existiert bereits")

    def test_batch_import_creates_profile_without_privileges_or_password(self):
        response = self.client.post(self.url, {"action": "preview", "json_text": self.payload})
        self.assertEqual(response.status_code, 200)
        response = self.client.post(self.url, {"action": "import", "selected": ["0"], "staff": []})
        self.assertRedirects(response, reverse("employee_list"))
        user = CustomUser.objects.get(email=self.person["email"])
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.profile.short_name, "Mia")


class EmployeeMinorityTests(TestCase):
    def test_is_minor_on_uses_exact_eighteenth_birthday(self):
        employee = EmployeeProfile(birth_date=date(2008, 6, 17))
        self.assertTrue(employee.is_minor_on(date(2026, 6, 16)))
        self.assertFalse(employee.is_minor_on(date(2026, 6, 17)))
        self.assertFalse(EmployeeProfile().is_minor_on(date(2026, 6, 16)))

    def test_february_29_birthdate_reaches_majority_on_february_28(self):
        employee = EmployeeProfile(birth_date=date(2008, 2, 29))
        self.assertFalse(employee.is_minor_on(date(2026, 2, 28)))

    def test_easter_sunday_calculation(self):
        from apps.common.services.solver_engine import _easter_sunday

        self.assertEqual(_easter_sunday(2026), date(2026, 4, 5))
        self.assertEqual(_easter_sunday(2025), date(2025, 4, 20))


class HomeDashboardLeitungTests(TestCase):
    def test_only_free_or_dash_assignments_are_collapsed(self):
        from apps.roster.models import DailyShiftAssignment, MonthlyRoster
        user = CustomUser.objects.create_user("leitung-home@test.local", "password")
        profile = EmployeeProfile.objects.create(user=user, short_name="Leitung", role_type="LEITUNG")
        today = __import__("django.utils.timezone", fromlist=["localdate"]).localdate()
        roster, _ = MonthlyRoster.objects.get_or_create(year=today.year, month=today.month, defaults={"status": "READY", "is_published": True})
        roster.status = "READY"
        roster.is_published = True
        roster.save()
        for offset in range(7):
            DailyShiftAssignment.objects.create(roster=roster, employee=profile, date=today + timedelta(days=offset), slot1="-", slot2="-")
        self.client.force_login(user)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Keine festen Schichten geplant")
        self.assertNotContains(response, "Frei -")


class AvailabilityOverviewTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        self.today = timezone.localdate()
        self.staff = CustomUser.objects.create_user("availability-staff@test.local", "password", is_staff=True)
        worker = CustomUser.objects.create_user("availability-ferie@test.local", "password")
        self.employee = EmployeeProfile.objects.create(
            user=worker, short_name="Ferienhelfer", role_type="FERIE",
            availability_periods=[
                {"start": (self.today - timedelta(days=10)).isoformat(), "end": (self.today - timedelta(days=5)).isoformat()},
                {"start": self.today.isoformat(), "end": (self.today + timedelta(days=5)).isoformat()},
            ],
        )

    def test_matrix_filters_zero_days_by_default_and_can_show_all(self):
        inactive_month = self.today.replace(day=1)
        inactive_worker = CustomUser.objects.create_user("zero-days@test.local", "password")
        EmployeeProfile.objects.create(user=inactive_worker, short_name="Ohne Tage", role_type="FERIE", availability_periods=[])
        self.client.force_login(self.staff)
        default = self.client.get(reverse("availability_overview"), {"year": inactive_month.year, "month": inactive_month.month})
        self.assertNotIn("Ohne Tage", [employee.short_name for employee in default.context["matrix_employees"]])
        self.assertContains(default, "Auch ohne Einträge anzeigen")
        all_workers = self.client.get(reverse("availability_overview"), {"year": inactive_month.year, "month": inactive_month.month, "show_all": "1"})
        self.assertIn("Ohne Tage", [employee.short_name for employee in all_workers.context["matrix_employees"]])

    def test_staff_required(self):
        response = self.client.get(reverse("availability_overview"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("availability_overview")).status_code, 200)

    def test_shows_ferie_availability_and_hides_past_period_by_default(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("availability_overview"))
        self.assertContains(response, "Ferienhelfer")
        self.assertContains(response, self.today.strftime("%d.%m.%Y"))
        self.assertNotContains(response, (self.today - timedelta(days=10)).isoformat())
        self.assertContains(response, "Dezember" if self.today.month == 12 else __import__("apps.roster.services", fromlist=["GERMAN_MONTHS"]).GERMAN_MONTHS[self.today.month])
        response = self.client.get(reverse("availability_overview"), {"show_past": "1"})
        past_start = self.today - timedelta(days=10)
        self.assertContains(response, past_start.strftime("%d.%m.%Y"))

    def test_upcoming_absence_text_and_periods_use_clear_padded_dates(self):
        no_period_user = CustomUser.objects.create_user("no-periods@test.local", "password")
        EmployeeProfile.objects.create(
            user=no_period_user, short_name="Ohne kommende Anwesenheit", role_type="FERIE",
            availability_periods=[],
        )
        self.client.force_login(self.staff)

        response = self.client.get(reverse("availability_overview"))

        self.assertContains(response, "Ferienhelfer ohne kommende Anwesenheit")
        self.assertContains(
            response,
            f"{self.today.strftime('%d.%m.%Y')} – {(self.today + timedelta(days=5)).strftime('%d.%m.%Y')}",
        )

    def test_staff_can_add_availability_period_from_drawer_and_update_matrix(self):
        from urllib.parse import urlencode

        self.client.force_login(self.staff)
        start = self.today + timedelta(days=10)
        next_url = f"{reverse('availability_overview')}?year={start.year}&month={start.month}"
        drawer_url = f"{reverse('availability_period_create')}?{urlencode({'drawer': '1', 'next': next_url})}"

        drawer = self.client.get(drawer_url, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "users/_availability_period_form_drawer.html")
        self.assertIn(self.employee, drawer.context["form"].fields["employee"].queryset)
        self.assertContains(drawer, "Ferienhelfer auswählen")

        response = self.client.post(
            drawer_url,
            {"employee": self.employee.pk, "start": start.isoformat(), "end": (start + timedelta(days=2)).isoformat()},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], next_url)
        self.employee.refresh_from_db()
        self.assertIn({"start": start.isoformat(), "end": (start + timedelta(days=2)).isoformat()}, self.employee.availability_periods)

        matrix = self.client.get(next_url)
        matrix_employee = next(employee for employee in matrix.context["matrix_employees"] if employee.pk == self.employee.pk)
        self.assertTrue(matrix_employee.day_availability[start.day - 1])

    def test_staff_can_delete_a_single_availability_period_and_matrix_updates(self):
        self.client.force_login(self.staff)
        next_url = f"{reverse('availability_overview')}?year={self.today.year}&month={self.today.month}"

        response = self.client.post(
            reverse("availability_period_delete", args=[self.employee.pk, 1]),
            {"next": next_url},
        )

        self.assertRedirects(response, next_url)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.availability_periods, [{
            "start": (self.today - timedelta(days=10)).isoformat(),
            "end": (self.today - timedelta(days=5)).isoformat(),
        }])
        matrix = self.client.get(next_url)
        matrix_employee = next(employee for employee in matrix.context["matrix_employees"] if employee.pk == self.employee.pk)
        self.assertFalse(matrix_employee.day_availability[self.today.day - 1])

    def test_non_staff_cannot_add_or_delete_availability_periods(self):
        self.client.force_login(self.employee.user)

        drawer = self.client.get(
            reverse("availability_period_create"), {"drawer": "1"}, HTTP_HX_REQUEST="true",
        )
        delete = self.client.post(reverse("availability_period_delete", args=[self.employee.pk, 1]))

        self.assertEqual(drawer.status_code, 302)
        self.assertEqual(delete.status_code, 302)
        self.employee.refresh_from_db()
        self.assertEqual(len(self.employee.availability_periods), 2)


class StaffAdministrationTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("staff@example.test", "password123", is_staff=True)
        self.worker = CustomUser.objects.create_user("worker@example.test", "password123")
        self.employee = EmployeeProfile.objects.create(user=self.worker, short_name="Alex")

    def test_employee_can_be_deleted_only_without_history_and_never_by_self_or_for_superuser(self):
        from apps.roster.models import DailyShiftAssignment, MonthlyRoster
        from apps.timekeeping.models import TimeEntry
        from apps.absences.models import OpenShiftGap, ReplacementRequest

        self.assertTrue(self.employee.can_be_deleted(self.staff))
        self.assertFalse(self.employee.can_be_deleted(self.worker))
        self.worker.is_superuser = True
        self.worker.save(update_fields=["is_superuser"])
        self.assertFalse(self.employee.can_be_deleted(self.staff))
        self.worker.is_superuser = False
        self.worker.save(update_fields=["is_superuser"])

        roster = MonthlyRoster.objects.create(year=2027, month=1)
        DailyShiftAssignment.objects.create(roster=roster, employee=self.employee, date=date(2027, 1, 1), slot1="F")
        self.assertFalse(self.employee.can_be_deleted(self.staff))
        DailyShiftAssignment.objects.all().delete()
        TimeEntry.objects.create(employee=self.employee, clock_in=__import__("django.utils.timezone", fromlist=["now"]).now())
        self.assertFalse(self.employee.can_be_deleted(self.staff))
        TimeEntry.objects.all().delete()
        AbsenceRequest.objects.create(employee=self.employee, absence_type="U", start_date=date(2027, 1, 1), end_date=date(2027, 1, 1))
        self.assertFalse(self.employee.can_be_deleted(self.staff))
        AbsenceRequest.objects.all().delete()
        gap = OpenShiftGap.objects.create(roster=roster, date=date(2027, 1, 1), original_employee=self.employee, missing_slot1="K")
        self.assertFalse(self.employee.can_be_deleted(self.staff))
        ReplacementRequest.objects.create(gap=gap, employee=self.employee)
        self.assertFalse(self.employee.can_be_deleted(self.staff))

    def test_django_success_message_uses_base_toast_container(self):
        from django.contrib.messages import constants
        from django.contrib.messages.storage.base import Message
        from django.test import RequestFactory
        from django.template.loader import render_to_string

        response = self.client.get(reverse('login'))
        request = RequestFactory().get('/')
        request.user = self.worker
        request.session = self.client.session
        request._messages = type('MessageStorage', (), {'__iter__': lambda self: iter([Message(constants.SUCCESS, 'Änderung gespeichert.')])})()
        html = render_to_string('base.html', {'user': self.worker}, request=request)

        self.assertIn('id="toast-container"', html)
        self.assertIn('data-toast-type="success"', html)
        self.assertIn('Änderung gespeichert.', html)
        self.assertIn('✓', html)
        self.assertNotIn('mb-6 space-y-2', html)
        self.assertEqual(response.status_code, 200)

    def test_admin_pages_reject_regular_employee(self):
        self.client.force_login(self.worker)
        for name in ("employee_list", "booking_list", "absence_list", "group_list"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_staff_can_create_employee_with_json_checkbox_values_and_invitation(self):
        from django.core import mail
        from django.test import override_settings
        from apps.common.models import EmailLog

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(reverse("employee_create"), {
                "email": "new@example.test", "short_name": "Neu",
                "role_type": "FSJ", "skills": ["K", "P_gruen"], "allowed_weekdays": ["0", "4"],
                "max_days_month": 20, "max_consecutive_days": 5,
            })
        self.assertEqual(response.status_code, 302)
        profile = EmployeeProfile.objects.get(user__email="new@example.test")
        self.assertEqual(profile.skills, ["K", "P_gruen"])
        self.assertEqual(profile.allowed_weekdays, [0, 4])
        self.assertFalse(profile.user.has_usable_password())
        self.assertFalse(profile.is_verified)
        self.assertTrue(profile.user.is_active)
        self.assertIsNotNone(profile.invitation_sent_at)
        self.assertFalse(profile.user.is_staff)
        self.assertFalse(profile.user.is_superuser)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EmailLog.objects.filter(email="new@example.test", status="sent").count(), 1)

    def test_employee_create_and_edit_roundtrip_all_profile_fields(self):
        import json
        self.client.force_login(self.staff)
        fields = {
            "email": "roundtrip@example.test", "short_name": "Rundlauf", "role_type": "PART_TIME",
            "birth_date": "1991-04-17", "skills": ["K", "H"], "preferences": json.dumps({"K": 3, "H": 8}),
            "can_m": "on", "only_half_day": "on", "is_staff": "on", "weekly_hours": "27.5",
            "annual_vacation_days": "31", "max_days_month": "17", "max_consecutive_days": "4",
            "allowed_weekdays": ["1", "3"],
            "simple_mode": "on",
            "availability_periods": json.dumps([{"start": "2099-06-01", "end": "2099-06-12"}]),
        }
        response = self.client.post(reverse("employee_create"), fields)
        self.assertEqual(response.status_code, 302)
        profile = EmployeeProfile.objects.get(user__email=fields["email"])
        profile.refresh_from_db()
        profile.user.refresh_from_db()
        for name, value in (("short_name", "Rundlauf"), ("birth_date", date(1991, 4, 17)),
                            ("role_type", "PART_TIME"), ("skills", ["K", "H"]), ("can_m", True),
                            ("only_half_day", True), ("weekly_hours", Decimal("27.50")),
                            ("annual_vacation_days", 31), ("max_days_month", 17),
                            ("max_consecutive_days", 4), ("allowed_weekdays", [1, 3]),
                            ("preferences", {"K": 3, "H": 8}),
                            ("availability_periods", [{"start": "2099-06-01", "end": "2099-06-12"}])):
            with self.subTest(field=name):
                self.assertEqual(getattr(profile, name), value)
        self.assertEqual(profile.user.email, "roundtrip@example.test")
        self.assertTrue(profile.user.is_staff)
        self.assertTrue(profile.simple_mode)

        updated = {**fields, "email": "roundtrip-edited@example.test", "short_name": "Editiert",
                   "birth_date": "1992-05-18", "skills": ["P", "W"], "preferences": json.dumps({"P": 25}),
                   "can_m": "", "only_half_day": "", "is_staff": "", "weekly_hours": "19.25",
                   "annual_vacation_days": "18", "max_days_month": "12", "max_consecutive_days": "3",
                   "allowed_weekdays": ["0", "6"],
                   "simple_mode": "",
                   "availability_periods": json.dumps([{"start": "2099-07-01", "end": "2099-07-20"}])}
        response = self.client.post(reverse("employee_edit", args=[profile.pk]), updated)
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        profile.user.refresh_from_db()
        self.assertEqual((profile.short_name, profile.birth_date, profile.role_type), ("Editiert", date(1992, 5, 18), "PART_TIME"))
        self.assertEqual(profile.skills, ["P", "W"])
        self.assertEqual(profile.preferences, {"P": 25})
        self.assertFalse(profile.can_m)
        self.assertFalse(profile.only_half_day)
        self.assertFalse(profile.user.is_staff)
        self.assertEqual(profile.user.email, "roundtrip-edited@example.test")
        self.assertEqual(profile.weekly_hours, Decimal("19.25"))
        self.assertEqual(profile.annual_vacation_days, 18)
        self.assertEqual((profile.max_days_month, profile.max_consecutive_days), (12, 3))
        self.assertEqual(profile.allowed_weekdays, [0, 6])
        self.assertEqual(profile.availability_periods, [{"start": "2099-07-01", "end": "2099-07-20"}])
        self.assertFalse(profile.simple_mode)

    def test_staff_checkbox_grants_administration_rights_and_self_edit_keeps_them(self):
        from django.test import override_settings

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(reverse("employee_create"), {
                "email": "alex@example.test", "short_name": "Alex",
                "role_type": "LEITUNG", "skills": ["K"], "allowed_weekdays": ["0", "1", "2", "3", "4"],
                "max_days_month": 22, "max_consecutive_days": 5, "is_staff": "on",
            })
        self.assertEqual(response.status_code, 302)
        alex = EmployeeProfile.objects.get(user__email="alex@example.test")
        self.assertTrue(alex.user.is_staff)
        self.assertFalse(alex.user.is_superuser)

        staff_profile = EmployeeProfile.objects.create(user=self.staff, short_name="Leitung", role_type="LEITUNG")
        response = self.client.post(reverse("employee_edit", args=[staff_profile.pk]), {
            "email": self.staff.email, "short_name": "Leitung", "role_type": "LEITUNG",
            "max_days_month": 22, "max_consecutive_days": 5,
        })
        self.assertEqual(response.status_code, 302)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.is_staff)

    def test_toggle_employee_active_supports_htmx_and_classic_redirect(self):
        self.client.force_login(self.staff)
        url = reverse("employee_toggle_active", args=[self.employee.pk])
        response = self.client.post(url, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'id="employee-row-{self.employee.pk}"')
        self.assertIn("app:toast", response["HX-Trigger"])
        self.employee.user.refresh_from_db()
        self.assertFalse(self.employee.user.is_active)
        response = self.client.post(url)
        self.assertRedirects(response, reverse("employee_list"))

    def test_employee_list_hides_inactive_by_default_and_can_show_them(self):
        self.employee.user.is_active = False
        self.employee.user.save(update_fields=["is_active"])
        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_list"))
        self.assertNotContains(response, "Alex")
        self.assertNotContains(response, "Zurücksetzen")
        response = self.client.get(reverse("employee_list"), {"show_inactive": "1"})
        self.assertContains(response, "Alex")
        self.assertContains(response, "Zurücksetzen")

    def test_employee_list_sorting_is_case_insensitive_whitelisted_and_preserves_filters(self):
        z_user = CustomUser.objects.create_user("z@example.test", "password123")
        a_user = CustomUser.objects.create_user("a@example.test", "password123")
        zed = EmployeeProfile.objects.create(user=z_user, short_name="zed")
        alpha = EmployeeProfile.objects.create(user=a_user, short_name="Alpha")
        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_list"), {"role": "FSJ", "q": "", "show_inactive": "1"})
        self.assertLess([e.short_name for e in response.context["employees"]].index("Alpha"), [e.short_name for e in response.context["employees"]].index("zed"))
        self.assertContains(response, "role=FSJ")
        response = self.client.get(reverse("employee_list"), {"sort": "verified", "dir": "desc", "role": "FSJ"})
        self.assertEqual(response.context["sort_key"], "verified")
        self.assertEqual(response.context["employees"][0], self.employee)  # existing profile is also unverified
        response = self.client.get(reverse("employee_list"), {"sort": "user__password", "dir": "BAD"})
        self.assertEqual(response.context["sort_key"], "name")
        self.assertEqual(response.context["sort_dir"], "asc")

    def test_employee_list_empty_filter_parameters_keep_queryset_filterable(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_list"), {
            "q": "", "role": "", "verification": "", "show_inactive": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["employees"], [self.employee])

    def test_employee_list_filters_by_role_and_search_query(self):
        fsj_user = CustomUser.objects.create_user("fsj@example.test", "password123")
        EmployeeProfile.objects.create(user=fsj_user, short_name="Jule", role_type="FSJ")
        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_list"), {"role": "FSJ", "q": "jul"})
        self.assertContains(response, "Jule")
        self.assertNotContains(response, "Alex")
        self.assertContains(response, "Filter aktiv")

    def test_ferie_availability_preserves_past_periods_and_only_accepts_current_or_future(self):
        from django.utils import timezone

        user = CustomUser.objects.create_user("ferienhelfer@example.test", "password123")
        today = timezone.localdate()
        old = {"start": (today - timedelta(days=10)).isoformat(), "end": (today - timedelta(days=2)).isoformat()}
        current = {"start": today.isoformat(), "end": (today + timedelta(days=2)).isoformat()}
        profile = EmployeeProfile.objects.create(user=user, short_name="Ferien", role_type="FERIE", availability_periods=[old, current])
        self.client.force_login(user)

        response = self.client.get(reverse("availability_periods"))
        self.assertContains(response, "Vergangene Zeiträume anzeigen (1)")
        self.assertNotContains(response, f"value=\"{old['start']}\"", html=False)

        tampered = {"start": (today - timedelta(days=8)).isoformat(), "end": (today - timedelta(days=1)).isoformat()}
        future = {"start": (today + timedelta(days=5)).isoformat(), "end": (today + timedelta(days=6)).isoformat()}
        response = self.client.post(reverse("availability_periods"), {
            "availability_periods": __import__("json").dumps([tampered, future]),
        })
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.availability_periods, [old, future])

    def test_employee_availability_period_is_saved(self):
        from django.test import override_settings

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(reverse("employee_create"), {
                "email": "holiday@example.test", "short_name": "Ferien",
                "role_type": "FERIE", "availability_periods": '[{"start":"2026-08-01","end":"2026-08-10"}]',
                "max_days_month": 22, "max_consecutive_days": 5,
            })
        self.assertEqual(response.status_code, 302)
        profile = EmployeeProfile.objects.get(user__email="holiday@example.test")
        self.assertEqual(profile.availability_periods, [{"start": "2026-08-01", "end": "2026-08-10"}])
        from datetime import date
        self.assertTrue(profile.is_available_on(date(2026, 8, 5)))
        self.assertFalse(profile.is_available_on(date(2026, 8, 11)))

    def test_booking_name_defaults_to_group_but_remains_editable(self):
        self.client.force_login(self.staff)
        group = GroupProfile.objects.create(name="Jugendgruppe Nord")
        start = date.today() + timedelta(days=10)
        links_mgmt = {"links-TOTAL_FORMS": "0", "links-INITIAL_FORMS": "0", "links-MIN_NUM_FORMS": "0", "links-MAX_NUM_FORMS": "100"}
        response = self.client.post(reverse("booking_create"), {
            "group_profile": group.pk, "custom_name": "", "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=2)).isoformat(), "guest_count": 25, **links_mgmt,
        })
        self.assertEqual(response.status_code, 302)
        booking = Booking.objects.get()
        self.assertEqual(booking.custom_name, "Jugendgruppe Nord")
        response = self.client.post(reverse("booking_edit", args=[booking.pk]), {
            "group_profile": group.pk, "custom_name": "Gemeindewochenende", "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=2)).isoformat(), "guest_count": 25, **links_mgmt,
        })
        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.custom_name, "Gemeindewochenende")

    def test_staff_direct_absence_is_approved(self):
        self.client.force_login(self.staff)
        start = date.today() + timedelta(days=20)
        response = self.client.post(reverse("absence_create"), {
            "employee": self.employee.pk, "absence_type": "SC", "start_date": start.isoformat(),
            "end_date": start.isoformat(), "reason": "Blockunterricht",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AbsenceRequest.objects.get().status, "APPROVED")

    def test_group_aliases_are_saved_as_json_list(self):
        self.client.force_login(self.staff)
        response = self.client.post(reverse("group_create"), {
            "save_group": "1", "name": "Jugendgruppe Nord", "aliases": "Jugendgruppe Nord, Jugendgruppe Nord Jugend",
            "general_notes": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(GroupProfile.objects.get().aliases, ["Jugendgruppe Nord", "Jugendgruppe Nord Jugend"])

    def test_password_reset_email_template_renders(self):
        from django.template.loader import render_to_string
        html = render_to_string(
            "emails/password_reset_email.html",
            {"protocol": "https", "domain": "example.test", "uid": "MQ", "token": "abc-123", "user": self.worker},
        )
        self.assertIn("https://example.test/password-reset-confirm/MQ/abc-123/", html)
        self.assertIn('<img src="https://example.test/static/img/dutyroster-mark.svg"', html)
        self.assertNotIn('src="/static/', html)

    def test_login_password_reset_link_is_not_boosted_into_login_form(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, 'href="/password-reset/" hx-boost="false" hx-disinherit="*"')
        self.assertNotContains(response, '<body hx-boost="true"')

    def test_password_reset_form_posts_as_full_page_and_redirects_to_done(self):
        form_response = self.client.get(reverse("password_reset"))
        self.assertContains(form_response, '<form method="post">')
        self.assertNotContains(form_response, 'hx-post="/password-reset/"')
        self.assertNotContains(form_response, 'hx-target="this"')
        self.assertNotContains(form_response, 'hx-swap="outerHTML"')

        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            post_response = self.client.post(reverse("password_reset"), {"email": self.worker.email})
        self.assertRedirects(post_response, reverse("password_reset_done"))

    def test_password_reset_email_html_contains_absolute_logo_url(self):
        from django.core import mail
        from django.test import override_settings

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            FRONTEND_URL="https://dienstplan.example.org/",
        ):
            response = self.client.post(reverse("password_reset"), {"email": self.worker.email})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        html_body, _ = mail.outbox[0].alternatives[0]
        self.assertIn('<img src="https://dienstplan.example.org/static/img/dutyroster-mark.svg"', html_body)
        self.assertNotIn('src="/static/', html_body)

        mail.outbox.clear()
        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            FRONTEND_URL="",
        ):
            self.client.post(reverse("password_reset"), {"email": self.worker.email})

        self.assertEqual(len(mail.outbox), 1)
        fallback_html, _ = mail.outbox[0].alternatives[0]
        self.assertRegex(fallback_html, r'<img src="https?://[^/]+/static/img/dutyroster-mark\.svg"')
        self.assertNotIn('src="/static/', fallback_html)

    def test_password_reset_sends_multipart_text_and_html_email(self):
        from django.core import mail
        from django.test import override_settings

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(reverse("password_reset"), {"email": self.worker.email})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertNotIn("<!doctype html>", message.body.lower())
        self.assertIn("/password-reset-confirm/", message.body)
        self.assertEqual(len(message.alternatives), 1)
        html_body, mimetype = message.alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("<!doctype html>", html_body.lower())
        self.assertIn("/password-reset-confirm/", html_body)
        self.assertIn("Hallo Alex,", html_body)
        self.assertIn("Hallo Alex,", message.body)

    def test_password_reset_greeting_falls_back_without_employee_profile(self):
        from django.core import mail
        from django.test import override_settings

        self.employee.delete()
        self.worker.first_name = "Sam"
        self.worker.save(update_fields=["first_name"])
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(reverse("password_reset"), {"email": self.worker.email})

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Hallo Sam,", mail.outbox[0].body)
        self.assertIn("Hallo Sam,", mail.outbox[0].alternatives[0][0])

    def test_non_htmx_login_redirects_normally(self):
        response = self.client.post(reverse("login"), {"email": "worker@example.test", "password": "password123"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    def test_htmx_login_shows_error_for_invalid_credentials(self):
        response = self.client.post(
            reverse("login"),
            {"email": "worker@example.test", "password": "wrong-password"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "E-Mail oder Passwort ist falsch.")
        self.assertContains(response, 'role="alert"')
        self.assertContains(response, 'id="toast-container" hx-swap-oob="beforeend"')
        self.assertContains(response, 'data-toast-type="error"')

    def test_non_htmx_login_shows_error_for_invalid_credentials(self):
        response = self.client.post(
            reverse("login"),
            {"email": "worker@example.test", "password": "wrong-password"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertContains(response, "E-Mail oder Passwort ist falsch.", status_code=401)
        self.assertContains(response, 'data-toast-type="error"', status_code=401)
        self.assertContains(response, 'role="alert"', status_code=401)
        self.assertNotContains(response, "mb-6 space-y-2", status_code=401)


class CapCaptchaTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user("captcha@example.test", "password123")
        self.login_url = reverse("login")
        self.reset_url = reverse("password_reset")

    def test_login_rejects_missing_or_invalid_cap_token(self):
        import io
        from unittest.mock import patch
        from django.test import override_settings

        settings = override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key/",
            CAP_SECRET="captcha-secret",
        )
        with settings, patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"success": false}')) as urlopen:
            response = self.client.post(self.login_url, {"email": self.user.email, "password": "password123"})
            self.assertEqual(response.status_code, 401)
            self.assertContains(response, "Bitte bestätige kurz die Sicherheitsprüfung (Captcha).", status_code=401)
            urlopen.assert_not_called()

            response = self.client.post(
                self.login_url,
                {"email": self.user.email, "password": "password123", "cap-token": "invalid-token"},
                HTTP_HX_REQUEST="true",
            )
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Bitte bestätige kurz die Sicherheitsprüfung (Captcha).")
            self.assertContains(response, 'role="alert"')
            urlopen.assert_called_once()

    def test_password_reset_rejects_missing_or_invalid_cap_without_sending_email(self):
        import io
        from django.core import mail
        from unittest.mock import patch
        from django.test import override_settings

        settings = override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key/",
            CAP_SECRET="captcha-secret",
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        )
        with settings, patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"success": false}')) as urlopen:
            for token in ("", "invalid-token"):
                with self.subTest(token=token):
                    payload = {"email": self.user.email}
                    if token:
                        payload["cap-token"] = token
                    response = self.client.post(self.reset_url, payload)
                    self.assertEqual(response.status_code, 400)
                    self.assertContains(
                        response,
                        "Bitte bestätige kurz die Sicherheitsprüfung (Captcha).",
                        status_code=400,
                    )
                    self.assertEqual(len(mail.outbox), 0)
            self.assertEqual(urlopen.call_count, 1)

    def test_login_succeeds_when_cap_token_is_verified(self):
        import io
        import json
        from unittest.mock import patch
        from django.test import override_settings

        with override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key/",
            CAP_SECRET="captcha-secret",
        ), patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"success": true}')) as urlopen:
            response = self.client.post(
                self.login_url,
                {"email": self.user.email, "password": "password123", "cap-token": "valid-token"},
            )

        self.assertRedirects(response, reverse("home"))
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://captcha.example.test/site-key/siteverify")
        self.assertEqual(json.loads(request.data), {"secret": "captcha-secret", "response": "valid-token"})
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)

    def test_password_reset_succeeds_when_cap_token_is_verified(self):
        import io
        from django.core import mail
        from unittest.mock import patch
        from django.test import override_settings

        with override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key/",
            CAP_SECRET="captcha-secret",
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ), patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"success": true}')):
            response = self.client.post(
                self.reset_url,
                {"email": self.user.email, "cap-token": "valid-token"},
            )

        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)

    def test_widget_is_loaded_from_cap_host_when_no_widget_url_is_configured(self):
        from django.test import override_settings

        with override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key/",
            CAP_WIDGET_URL="",
        ):
            login_response = self.client.get(self.login_url)
            reset_response = self.client.get(self.reset_url)

        for response in (login_response, reset_response):
            self.assertContains(response, 'src="https://captcha.example.test/assets/widget.js"')
        self.assertContains(login_response, 'data-cap-api-endpoint="https://captcha.example.test/site-key/"')
        self.assertContains(login_response, 'name="cap-token" id="cap-token"')
        self.assertContains(login_response, 'hx-trigger="cap-submit"')
        self.assertContains(login_response, 'src="/static/js/cap-login.js"')
        self.assertNotContains(login_response, '<cap-widget')
        self.assertContains(reset_response, 'data-cap-api-endpoint="https://captcha.example.test/site-key/"')
        self.assertContains(reset_response, '<cap-widget id="cap-widget" required')

    def test_verification_fails_closed_on_network_or_json_errors(self):
        import io
        import urllib.error
        from unittest.mock import patch
        from django.test import override_settings
        from apps.common.captcha import verify_cap_token

        with override_settings(
            CAP_ENABLED=True,
            CAP_API_ENDPOINT="https://captcha.example.test/site-key",
            CAP_SECRET="captcha-secret",
        ):
            with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                self.assertFalse(verify_cap_token("token"))
            with patch("urllib.request.urlopen", return_value=io.BytesIO(b"not-json")):
                self.assertFalse(verify_cap_token("token"))


class ProfileAndPasswordTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user("profile@example.test", "Password123!")
        self.profile = EmployeeProfile.objects.create(user=self.user, short_name="Profil")
        self.client.force_login(self.user)

    def test_profile_notification_preferences_update(self):
        response = self.client.post(reverse("profile"), {
            "email_on_roster_publish": "on", "email_on_absence_decision": "on",
            "prefer_push_over_email": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.email_on_roster_publish)
        self.assertFalse(self.profile.email_on_replacement_request)
        self.assertTrue(self.profile.email_on_absence_decision)
        self.assertFalse(self.profile.email_weekly_summary)
        self.assertTrue(self.profile.prefer_push_over_email)

        self.client.post(reverse("profile"), {
            "email_on_roster_publish": "on", "email_on_absence_decision": "on",
        })
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.prefer_push_over_email)

    def test_profile_displays_push_controls_and_simple_mode_links_to_them(self):
        from django.test import override_settings

        with override_settings(VAPID_PUBLIC_KEY="public-vapid-key"):
            response = self.client.get(reverse("profile"))

        self.assertContains(response, "Handy-Benachrichtigungen (Push)")
        self.assertContains(response, "Bei aktivem Handy-Push keine zusätzlichen E-Mails senden")
        self.assertContains(response, "🔔 Push auf diesem Gerät aktivieren")
        self.assertContains(response, "Test-Push senden")
        self.assertContains(response, "Deaktivieren")
        self.assertContains(response, 'data-public-key="public-vapid-key"')

        self.profile.simple_mode = True
        self.profile.save(update_fields=["simple_mode"])
        dashboard = self.client.get(reverse("home"))
        self.assertContains(dashboard, "Push-Benachrichtigungen kannst du auf diesem Gerät in deinem Profil einrichten.")
        self.assertContains(dashboard, f'href="{reverse("profile")}"')

    def test_password_change_requires_current_password_and_updates_auth(self):
        response = self.client.post(reverse("password_change"), {
            "old_password": "Password123!", "new_password1": "New-password-456!", "new_password2": "New-password-456!",
        })
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("New-password-456!"))



class EmployeeInvitationTests(TestCase):
    def test_create_ort_without_initial_password_uses_only_replacement_notifications(self):
        staff = CustomUser.objects.create_user("ort-staff@example.test", "password123", is_staff=True)
        self.client.force_login(staff)
        response = self.client.post(reverse("employee_create"), {
            "email": "ort@example.test", "short_name": "Ortshelfer", "role_type": "ORT",
            "skills": ["K"], "allowed_weekdays": ["0", "1", "2", "3", "4", "5", "6"],
            "max_days_month": 0, "max_consecutive_days": 0,
        })
        self.assertEqual(response.status_code, 302)
        profile = EmployeeProfile.objects.get(user__email="ort@example.test")
        self.assertFalse(profile.user.has_usable_password())
        self.assertEqual(profile.weekly_hours, Decimal("0"))
        self.assertEqual(profile.annual_vacation_days, 0)
        self.assertFalse(profile.email_on_roster_publish)
        self.assertTrue(profile.email_on_replacement_request)
        self.assertFalse(profile.email_on_absence_decision)
        self.assertFalse(profile.email_weekly_summary)

    @classmethod
    def setUpTestData(cls):
        cls.staff = CustomUser.objects.create_user("invite-staff@example.test", "password123", is_staff=True)
        cls.worker = CustomUser.objects.create_user("invite-worker@example.test", "password123")
        cls.worker_profile = EmployeeProfile.objects.create(user=cls.worker, short_name="Alex")

    def test_create_employee_sets_unusable_password_and_sends_html_invitation(self):
        from django.core import mail
        from django.test import override_settings
        from apps.common.models import EmailLog

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(
                reverse("employee_create"),
                {
                    "email": "maja@example.test",
                    "short_name": "Maja",
                    "role_type": "FSJ",
                    "max_days_month": 20,
                    "max_consecutive_days": 5,
                },
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        profile = EmployeeProfile.objects.get(user__email="maja@example.test")
        self.assertFalse(profile.user.has_usable_password())
        self.assertFalse(profile.is_verified)
        self.assertTrue(profile.user.is_active)
        self.assertIsNotNone(profile.invitation_sent_at)

        self.assertEqual(len(mail.outbox), 1)
        html_body, mimetype = mail.outbox[0].alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("Hallo Maja,", html_body)
        self.assertIn("/einladung/", html_body)
        self.assertIn("Passwort festlegen", html_body)
        self.assertEqual(EmailLog.objects.filter(user=profile.user, status="sent").count(), 1)
        self.assertContains(response, "Nicht verifiziert")

    def test_create_employee_with_invalid_domain_saves_user_and_skips_mail(self):
        from django.core import mail
        from django.test import override_settings
        from apps.common.models import EmailLog

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(
                reverse("employee_create"),
                {
                    "email": "dummy@example.invalid",
                    "short_name": "Dummy",
                    "role_type": "FSJ",
                    "max_days_month": 20,
                    "max_consecutive_days": 5,
                },
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        profile = EmployeeProfile.objects.get(user__email="dummy@example.invalid")
        self.assertFalse(profile.is_verified)
        self.assertIsNone(profile.invitation_sent_at)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(EmailLog.objects.count(), 0)
        self.assertContains(response, ".invalid")

    def test_create_employee_when_mail_fails_saves_user_with_warning(self):
        from unittest.mock import patch

        self.client.force_login(self.staff)
        with patch("apps.common.services.mail.MailService.send_mail", return_value=False):
            response = self.client.post(
                reverse("employee_create"),
                {
                    "email": "fail@example.test",
                    "short_name": "Fail",
                    "role_type": "FSJ",
                    "max_days_month": 20,
                    "max_consecutive_days": 5,
                },
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        profile = EmployeeProfile.objects.get(user__email="fail@example.test")
        self.assertFalse(profile.is_verified)
        self.assertIsNone(profile.invitation_sent_at)
        self.assertContains(response, "konnte nicht gesendet werden")

    def test_invitation_confirm_sets_password_verifies_user_and_invalidates_token(self):
        import re
        from django.core import mail
        from django.test import override_settings

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.client.post(reverse("employee_create"), {
                "email": "lena@example.test",
                "short_name": "Lena",
                "role_type": "FSJ",
                "max_days_month": 20,
                "max_consecutive_days": 5,
            })

        self.client.logout()
        html_body = mail.outbox[0].alternatives[0][0]
        match = re.search(r'https?://[^"\'\s]+(/einladung/[^"\'\s]+)', html_body)
        self.assertIsNotNone(match)
        invite_path = match.group(1)

        get_resp = self.client.get(invite_path, follow=True)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Willkommen im Team, Lena!")

        post_resp = self.client.post(
            get_resp.request["PATH_INFO"],
            {"new_password1": "StarkesPasswort123!", "new_password2": "StarkesPasswort123!"},
            follow=True,
        )
        self.assertEqual(post_resp.status_code, 200)
        self.assertEqual(post_resp.request["PATH_INFO"], reverse("login"))
        self.assertContains(post_resp, "Dein Passwort wurde festgelegt")

        profile = EmployeeProfile.objects.get(user__email="lena@example.test")
        self.assertTrue(profile.is_verified)
        self.assertTrue(profile.user.has_usable_password())
        self.assertTrue(profile.user.check_password("StarkesPasswort123!"))

        reuse_resp = self.client.get(invite_path)
        self.assertEqual(reuse_resp.status_code, 200)
        self.assertContains(reuse_resp, "Einladungslink ungültig oder abgelaufen")

    def test_employee_list_verification_filter(self):
        unverified_user = CustomUser.objects.create_user("unv@example.test", None)
        EmployeeProfile.objects.create(user=unverified_user, short_name="Unverifiziert", role_type="FSJ")
        self.client.force_login(self.staff)

        resp_unv = self.client.get(reverse("employee_list"), {"verification": "unverified"})
        self.assertContains(resp_unv, "Unverifiziert")
        self.assertNotContains(resp_unv, "Alex")

        resp_ver = self.client.get(reverse("employee_list"), {"verification": "verified"})
        self.assertContains(resp_ver, "Alex")
        self.assertNotContains(resp_ver, "Unverifiziert")

    def test_single_resend_requires_staff_and_supports_htmx_and_classic(self):
        from django.core import mail
        from django.test import override_settings

        unverified_user = CustomUser.objects.create_user("single@example.test", None)
        profile = EmployeeProfile.objects.create(user=unverified_user, short_name="Single", role_type="FSJ")
        url = reverse("employee_resend_invitation", args=[profile.pk])

        self.client.force_login(self.worker)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(len(mail.outbox), 0)

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            htmx_resp = self.client.post(url, HTTP_HX_REQUEST="true")
            self.assertEqual(htmx_resp.status_code, 200)
            self.assertContains(htmx_resp, f'id="employee-row-{profile.pk}"')
            self.assertContains(htmx_resp, "Erneut senden")
            self.assertIn("app:toast", htmx_resp["HX-Trigger"])

            classic_resp = self.client.post(url)
            self.assertRedirects(classic_resp, reverse("employee_list"))

        profile.refresh_from_db()
        self.assertIsNotNone(profile.invitation_sent_at)
        self.assertEqual(len(mail.outbox), 2)

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            verified_resp = self.client.post(
                reverse("employee_resend_invitation", args=[self.worker_profile.pk]),
                HTTP_HX_REQUEST="true",
            )
            self.assertEqual(verified_resp.status_code, 200)
            self.assertIn("bereits verifiziert", verified_resp["HX-Trigger"])
        self.assertEqual(len(mail.outbox), 2)

    def test_mass_resend_requires_staff_and_skips_invalid_verified_and_inactive(self):
        from django.core import mail
        from django.test import override_settings

        active_unverified = CustomUser.objects.create_user("active-unv@example.test", None, is_active=True)
        p_active = EmployeeProfile.objects.create(user=active_unverified, short_name="AktivOffen")

        invalid_unverified = CustomUser.objects.create_user("placeholder@example.invalid", None, is_active=True)
        p_invalid = EmployeeProfile.objects.create(user=invalid_unverified, short_name="Platzhalter")

        inactive_unverified = CustomUser.objects.create_user("inactive-unv@example.test", None, is_active=False)
        p_inactive = EmployeeProfile.objects.create(user=inactive_unverified, short_name="InaktivOffen")

        url = reverse("employee_resend_all_invitations")

        self.client.force_login(self.worker)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(len(mail.outbox), 0)

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            resp = self.client.post(url, follow=True)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["active-unv@example.test"])

        p_active.refresh_from_db()
        p_invalid.refresh_from_db()
        p_inactive.refresh_from_db()
        self.assertIsNotNone(p_active.invitation_sent_at)
        self.assertIsNone(p_invalid.invitation_sent_at)
        self.assertIsNone(p_inactive.invitation_sent_at)
        self.assertContains(resp, "1 Einladung(en) gesendet, 1 Platzhalter (.invalid) übersprungen.")

    def test_employee_preferences_create_edit_and_omit_backward_compat(self):
        from django.test import override_settings
        from apps.users.forms import EmployeeForm

        self.client.force_login(self.staff)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            resp = self.client.post(reverse("employee_create"), {
                "email": "prefs@example.test", "short_name": "Prefs", "role_type": "FSJ",
                "skills": ["K", "FD"], "allowed_weekdays": ["0", "1"],
                "max_days_month": 20, "max_consecutive_days": 5,
                "preferences": '{"K": 8, "FD": 25, "H": 3}',
            })
        self.assertEqual(resp.status_code, 302)
        profile = EmployeeProfile.objects.get(user__email="prefs@example.test")
        # Unchecked skill "H" is filtered out cleanly
        self.assertEqual(profile.preferences, {"K": 8, "FD": 25})

        # Edit GET renders initial JSON & integrated skill preference controls
        get_resp = self.client.get(reverse("employee_edit", args=[profile.pk]))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "data-skill-preference-pills")
        self.assertContains(get_resp, 'id="preferences-initial"')

        # Edit POST omitting "preferences" keeps existing preferences intact
        omit_resp = self.client.post(reverse("employee_edit", args=[profile.pk]), {
            "email": "prefs@example.test", "short_name": "PrefsUpdated", "role_type": "FSJ",
            "skills": ["K", "FD"], "allowed_weekdays": ["0", "1"],
            "max_days_month": 20, "max_consecutive_days": 5,
        })
        self.assertEqual(omit_resp.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.preferences, {"K": 8, "FD": 25})

        # Edit POST with updated skills & preferences updates and prunes removed skills
        update_resp = self.client.post(reverse("employee_edit", args=[profile.pk]), {
            "email": "prefs@example.test", "short_name": "PrefsUpdated", "role_type": "FSJ",
            "skills": ["K", "H"], "allowed_weekdays": ["0", "1"],
            "max_days_month": 20, "max_consecutive_days": 5,
            "preferences": '{"K": 0, "H": 3, "FD": 25}',
        })
        self.assertEqual(update_resp.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.preferences, {"K": 0, "H": 3})

        # Invalid preference payload fails validation cleanly
        bad_form = EmployeeForm(
            data={
                "email": "prefs@example.test", "short_name": "PrefsUpdated", "role_type": "FSJ",
                "skills": ["K"], "max_days_month": 20, "max_consecutive_days": 5,
                "preferences": '{"K": -1}',
            },
            instance=profile,
            user_instance=profile.user,
        )
        self.assertFalse(bad_form.is_valid())
        self.assertIn("preferences", bad_form.errors)

        ort_response = self.client.post(reverse("employee_create"), {
            "email": "ort-helper@example.test", "short_name": "Ortshilfe", "role_type": "ORT",
            "skills": ["K"], "allowed_weekdays": ["0", "1", "2", "3", "4", "5", "6"],
            "max_days_month": 22, "max_consecutive_days": 5,
        })
        self.assertEqual(ort_response.status_code, 302)
        ort = EmployeeProfile.objects.get(user__email="ort-helper@example.test")
        self.assertEqual(ort.weekly_hours, 0)
        self.assertEqual(ort.annual_vacation_days, 0)
        self.assertFalse(ort.user.has_usable_password())
        self.assertFalse(ort.email_on_roster_publish)
        self.assertTrue(ort.email_on_replacement_request)
        self.assertFalse(ort.email_on_absence_decision)
        self.assertFalse(ort.email_weekly_summary)


class EmployeeDetailAndFormLayoutTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("detail-staff@example.test", "password123", is_staff=True)
        self.staff_profile = EmployeeProfile.objects.create(user=self.staff, short_name="Leitung", role_type="LEITUNG")
        self.worker = CustomUser.objects.create_user("detail-worker@example.test", "password123")
        self.employee = EmployeeProfile.objects.create(user=self.worker, short_name="Alex")

    def test_employee_detail_requires_staff_and_shows_cards_and_links(self):
        from django.utils import timezone
        from apps.timekeeping.models import TimeEntry

        detail_url = reverse("employee_detail", args=[self.employee.pk])
        self.assertEqual(self.client.get(detail_url).status_code, 302)
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(detail_url).status_code, 302)

        today = timezone.localdate()
        now = timezone.localtime()
        TimeEntry.objects.create(
            employee=self.employee,
            clock_in=now - timedelta(hours=2),
            clock_out=now,
        )
        TimeEntry.objects.create(employee=self.employee, clock_in=now)

        self.employee.role_type = "FERIE"
        self.employee.skills = ["K", "FD"]
        self.employee.preferences = {"K": 0, "FD": 8}
        self.employee.can_m = True
        self.employee.only_half_day = True
        self.employee.allowed_weekdays = [0, 4]
        self.employee.max_days_month = 12
        self.employee.max_consecutive_days = 4
        past_end = (today - timedelta(days=2)).isoformat()
        future_start = (today + timedelta(days=5)).isoformat()
        future_end = (today + timedelta(days=10)).isoformat()
        self.employee.availability_periods = [
            {"start": (today - timedelta(days=10)).isoformat(), "end": past_end},
            {"start": future_start, "end": future_end},
        ]
        self.employee.save()
        self.worker.is_staff = True
        self.worker.save(update_fields=["is_staff"])

        AbsenceRequest.objects.create(
            employee=self.employee, absence_type="U", status="APPROVED",
            start_date=today + timedelta(days=1), end_date=today + timedelta(days=2), reason="Sommer",
        )
        AbsenceRequest.objects.create(
            employee=self.employee, absence_type="F", status="PENDING",
            start_date=today + timedelta(days=3), end_date=today + timedelta(days=3),
        )
        AbsenceRequest.objects.create(
            employee=self.employee, absence_type="U", status="REJECTED",
            start_date=today + timedelta(days=4), end_date=today + timedelta(days=4), reason="AbgelehntTest",
        )
        AbsenceRequest.objects.create(
            employee=self.employee, absence_type="U", status="APPROVED",
            start_date=today - timedelta(days=5), end_date=today - timedelta(days=3), reason="VergangenTest",
        )

        self.client.force_login(self.staff)
        resp = self.client.get(detail_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Alex")
        self.assertContains(resp, "Ferienhelfer")
        self.assertContains(resp, "Verwaltungsrechte")
        self.assertContains(resp, reverse("employee_edit", args=[self.employee.pk]))
        self.assertContains(resp, reverse("employee_toggle_active", args=[self.employee.pk]))
        self.assertContains(resp, "2,00 h")
        self.assertContains(resp, "Aktuell eingestempelt")
        self.assertContains(resp, reverse("employee_time_detail", args=[self.employee.pk]))
        self.assertContains(resp, f"{reverse('absence_board')}?person={self.employee.pk}")
        self.assertContains(resp, f"{reverse('sick_leave')}?person={self.employee.pk}")
        self.assertContains(resp, "Sommer")
        self.assertNotContains(resp, "AbgelehntTest")
        self.assertNotContains(resp, "VergangenTest")
        self.assertContains(resp, "Gern")
        self.assertContains(resp, "Ungern")
        self.assertContains(resp, "Montag")
        self.assertContains(resp, "Freitag")
        self.assertContains(resp, f"{future_start} bis {future_end}")
        self.assertNotContains(resp, past_end)

    def test_team_list_and_timekeeping_link_to_employee_detail(self):
        self.client.force_login(self.staff)
        detail_url = reverse("employee_detail", args=[self.employee.pk])
        edit_url = reverse("employee_edit", args=[self.employee.pk])

        list_resp = self.client.get(reverse("employee_list"))
        self.assertContains(list_resp, f'class="employee-detail-link hover:text-primary-700 hover:underline" href="{detail_url}"')
        self.assertContains(list_resp, f'href="{edit_url}"')

        tk_resp = self.client.get(reverse("timekeeping_overview"), {"employee": self.employee.pk})
        self.assertContains(tk_resp, f'href="{detail_url}"')
        self.assertContains(tk_resp, "Zum Mitarbeiterprofil")

        toggle_resp = self.client.post(reverse("employee_toggle_active", args=[self.employee.pk]), {"next": detail_url})
        self.assertRedirects(toggle_resp, detail_url)
        self.worker.refresh_from_db()
        self.assertFalse(self.worker.is_active)

    def test_employee_form_tabs_and_error_auto_open(self):
        self.client.force_login(self.staff)

        create_resp = self.client.get(reverse("employee_create"))
        self.assertEqual(create_resp.status_code, 200)
        self.assertNotContains(create_resp, 'id="master-data-details"')
        self.assertContains(create_resp, "Einsatz &amp; Fähigkeiten")
        self.assertContains(create_resp, "Arbeitszeit &amp; Limits")
        self.assertContains(create_resp, "Konto &amp; Stammdaten")
        self.assertContains(create_resp, "Rolle")
        self.assertContains(create_resp, "novalidate")
        self.assertContains(create_resp, "data-skill-preference-pills")
        self.assertNotContains(create_resp, 'id="preferences-list"')
        self.assertEqual(create_resp.context["employee_active_tab"], "account")

        edit_url = reverse("employee_edit", args=[self.employee.pk])
        edit_get = self.client.get(edit_url)
        self.assertEqual(edit_get.status_code, 200)
        self.assertNotContains(edit_get, "Bitte prüfe die markierten Felder.")
        self.assertContains(edit_get, 'data-initial-tab="assignment"')
        self.assertContains(edit_get, 'id="employee-tab-work"')
        self.assertContains(edit_get, 'name="employment_start_date"')
        self.assertContains(edit_get, 'name="employment_end_date"')
        self.assertEqual(edit_get.context["employee_active_tab"], "assignment")

        drawer_get = self.client.get(f"{edit_url}?drawer=1", HTTP_HX_REQUEST="true")
        self.assertEqual(drawer_get.status_code, 200)
        self.assertNotContains(drawer_get, "Bitte prüfe die markierten Felder.")
        self.assertNotContains(drawer_get, "Alex bearbeiten</h1>")
        self.assertContains(drawer_get, 'data-initial-tab="assignment"')

        bad_post = self.client.post(edit_url, {
            "email": self.staff.email, "short_name": "Alex", "role_type": "FSJ",
            "max_days_month": 20, "max_consecutive_days": 5,
        })
        self.assertEqual(bad_post.status_code, 200)
        self.assertContains(bad_post, "Bitte prüfe die markierten Felder.")
        self.assertContains(bad_post, 'data-initial-tab="account"')
        self.assertEqual(bad_post.context["employee_active_tab"], "account")
        self.assertIn("account", bad_post.context["employee_tabs_with_errors"])

        work_error = self.client.post(edit_url, {
            "email": self.worker.email, "short_name": "Alex", "role_type": "FSJ",
            "max_days_month": 20, "max_consecutive_days": 5,
            "employment_start_date": "2027-08-31", "employment_end_date": "2026-09-15",
        })
        self.assertEqual(work_error.status_code, 200)
        self.assertEqual(work_error.context["employee_active_tab"], "work")
        self.assertIn("work", work_error.context["employee_tabs_with_errors"])

        drawer_bad_post = self.client.post(
            f"{edit_url}?drawer=1",
            {"email": "", "short_name": ""},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(drawer_bad_post.status_code, 200)
        self.assertContains(drawer_bad_post, "Bitte prüfe die markierten Felder.")
        self.assertContains(drawer_bad_post, 'data-initial-tab="account"')

        ok_post = self.client.post(edit_url, {
            "email": self.worker.email, "short_name": "Alex", "role_type": "FSJ",
            "skills": ["K"], "allowed_weekdays": ["0", "1"],
            "max_days_month": 18, "max_consecutive_days": 4,
            "employment_start_date": "2026-09-15", "employment_end_date": "2027-08-31",
            "preferences": '{"K": 3}',
        })
        self.assertRedirects(ok_post, reverse("employee_list"))
        self.employee.refresh_from_db()
        self.worker.refresh_from_db()
        self.assertEqual(self.worker.email, "detail-worker@example.test")
        self.assertEqual(self.employee.short_name, "Alex")
        self.assertEqual(self.employee.max_days_month, 18)
        self.assertEqual(self.employee.employment_start_date, date(2026, 9, 15))
        self.assertEqual(self.employee.employment_end_date, date(2027, 8, 31))

    def test_employee_edit_renders_saved_dates_as_iso_values_on_full_page_and_drawer(self):
        self.client.force_login(self.staff)
        edit_url = reverse("employee_edit", args=[self.employee.pk])
        dates = {
            "birth_date": "1990-04-03",
            "employment_start_date": "2026-09-15",
            "employment_end_date": "2027-08-31",
        }

        response = self.client.post(edit_url, {
            "email": self.worker.email, "short_name": "Alex", "role_type": "FSJ",
            "skills": ["K"], "allowed_weekdays": ["0", "1"],
            "max_days_month": 18, "max_consecutive_days": 4,
            **dates,
        })

        self.assertRedirects(response, reverse("employee_list"))
        self.employee.refresh_from_db()
        for field, value in dates.items():
            self.assertEqual(getattr(self.employee, field), date.fromisoformat(value))

        for url, headers in ((edit_url, {}), (f"{edit_url}?drawer=1", {"HTTP_HX_REQUEST": "true"})):
            with self.subTest(url=url):
                page = self.client.get(url, **headers)
                self.assertEqual(page.status_code, 200)
                for value in dates.values():
                    self.assertContains(page, f'value="{value}"')

    def test_employee_create_prefills_start_from_global_date_without_saving_it_when_omitted(self):
        from django.utils import timezone
        from apps.common.models import GlobalSettings

        today = timezone.localdate()
        settings_object = GlobalSettings.load()
        settings_object.timekeeping_start_date = today - timedelta(days=10)
        settings_object.save(update_fields=["timekeeping_start_date"])
        self.client.force_login(self.staff)
        url = reverse("employee_create")

        page = self.client.get(url)
        self.assertContains(page, f'value="{today.isoformat()}"')
        self.assertContains(page, f"Leer = globaler Start ({settings_object.timekeeping_start_date:%d.%m.%Y})")

        response = self.client.post(url, {
            "email": "start-default@example.invalid", "short_name": "StartDefault", "role_type": "FSJ",
            "max_days_month": 18, "max_consecutive_days": 4,
        })

        self.assertRedirects(response, reverse("employee_list"))
        employee = EmployeeProfile.objects.get(user__email="start-default@example.invalid")
        self.assertIsNone(employee.employment_start_date)

    def test_employee_create_drawer_is_opt_in_and_invalid_posts_stay_in_partial(self):
        self.client.force_login(self.staff)
        url = reverse("employee_create")

        direct = self.client.get(url, {"drawer": "1"})
        self.assertEqual(direct.status_code, 200)
        self.assertTemplateUsed(direct, "users/employee_form.html")
        self.assertContains(direct, 'id="app-drawer"')

        drawer = self.client.get(url, {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "users/_employee_form_drawer.html")
        self.assertContains(drawer, 'data-drawer-form')
        self.assertNotContains(drawer, 'id="app-drawer"')

        invalid = self.client.post(
            f"{url}?drawer=1&next=%2Fverwaltung%2Fteam%2F",
            {"email": "", "short_name": ""},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertTemplateUsed(invalid, "users/_employee_form_drawer.html")
        self.assertContains(invalid, 'class="form-field-error"')


class WeeklyHoursChangeTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("hours-staff@test.local", "password", is_staff=True)
        self.employee_user = CustomUser.objects.create_user("hours-worker@test.local", "password")
        self.employee = EmployeeProfile.objects.create(
            user=self.employee_user, short_name="Hours", weekly_hours=Decimal("32"),
        )

    def employee_form_data(self):
        return {
            "email": self.employee_user.email, "short_name": self.employee.short_name,
            "role_type": "FSJ", "weekly_hours": "32", "annual_vacation_days": "26",
            "max_days_month": "22", "max_consecutive_days": "5",
        }

    def test_weekly_hours_are_selected_by_effective_date(self):
        self.assertEqual(self.employee.get_weekly_hours_on(date(2027, 1, 31)), Decimal("32"))
        self.employee.hours_changes.create(effective_from=date(2027, 2, 1), weekly_hours=Decimal("40"))
        self.employee.hours_changes.create(effective_from=date(2027, 3, 1), weekly_hours=Decimal("24"))

        self.assertEqual(self.employee.get_weekly_hours_on(date(2027, 1, 31)), Decimal("32"))
        self.assertEqual(self.employee.get_weekly_hours_on(date(2027, 2, 1)), Decimal("40"))
        self.assertEqual(self.employee.get_weekly_hours_on(date(2027, 3, 1)), Decimal("24"))

    def test_employee_detail_can_create_list_and_delete_hours_changes(self):
        self.client.force_login(self.staff)
        detail_url = reverse("employee_detail", args=[self.employee.pk])
        self.assertContains(self.client.get(detail_url), "Geplante Wochenstunden")

        created = self.client.post(detail_url, {
            "add_weekly_hours_change": "1", "effective_from": "2027-02-01", "weekly_hours": "40.00",
        })
        self.assertRedirects(created, detail_url)
        change = self.employee.hours_changes.get()
        detail = self.client.get(detail_url)
        self.assertContains(detail, "01.02.2027")
        self.assertContains(detail, "40,00 h")

        deleted = self.client.post(reverse(
            "weekly_hours_change_delete", args=[self.employee.pk, change.pk],
        ))
        self.assertRedirects(deleted, detail_url)
        self.assertFalse(self.employee.hours_changes.exists())

    def test_employee_form_can_create_edit_and_delete_scheduled_hours(self):
        from html.parser import HTMLParser
        import json

        class NestedFormParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.open_forms = 0
                self.has_nested_form = False

            def handle_starttag(self, tag, attrs):
                if tag == "form":
                    self.has_nested_form |= self.open_forms > 0
                    self.open_forms += 1

            def handle_endtag(self, tag):
                if tag == "form":
                    self.open_forms -= 1

        self.client.force_login(self.staff)
        edit_url = reverse("employee_edit", args=[self.employee.pk])
        drawer = self.client.get(f"{edit_url}?drawer=1", HTTP_HX_REQUEST="true")
        self.assertContains(drawer, "Geplante Wochenstunden")
        self.assertContains(drawer, 'name="weekly_hours_changes"')
        self.assertContains(drawer, "+ Stundenänderung planen")
        parser = NestedFormParser()
        parser.feed(drawer.content.decode())
        self.assertFalse(parser.has_nested_form)

        data = self.employee_form_data()
        data["weekly_hours_changes"] = json.dumps([
            {"effective_from": "2027-02-01", "weekly_hours": "40.00"},
        ])
        created = self.client.post(edit_url, data)
        self.assertRedirects(created, reverse("employee_list"))
        change = self.employee.hours_changes.get()
        self.assertEqual(change.weekly_hours, Decimal("40.00"))
        self.assertContains(self.client.get(reverse("employee_detail", args=[self.employee.pk])), "40,00 h")

        data["weekly_hours_changes"] = json.dumps([
            {"effective_from": "2027-02-01", "weekly_hours": "36.50"},
            {"effective_from": "2027-04-01", "weekly_hours": "24.00"},
        ])
        updated = self.client.post(edit_url, data)
        self.assertRedirects(updated, reverse("employee_list"))
        change.refresh_from_db()
        self.assertEqual(change.weekly_hours, Decimal("36.50"))
        self.assertEqual(self.employee.hours_changes.count(), 2)
        self.assertContains(self.client.get(reverse("employee_detail", args=[self.employee.pk])), "36,50 h")

        data["weekly_hours_changes"] = "[]"
        deleted = self.client.post(edit_url, data)
        self.assertRedirects(deleted, reverse("employee_list"))
        self.assertFalse(self.employee.hours_changes.exists())

    def test_employee_form_without_scheduled_hours_field_preserves_existing_changes(self):
        self.client.force_login(self.staff)
        change = self.employee.hours_changes.create(
            effective_from=date(2027, 2, 1), weekly_hours=Decimal("40.00"),
        )

        response = self.client.post(
            reverse("employee_edit", args=[self.employee.pk]), self.employee_form_data(),
        )

        self.assertRedirects(response, reverse("employee_list"))
        self.assertTrue(self.employee.hours_changes.filter(
            pk=change.pk, weekly_hours=Decimal("40.00"),
        ).exists())
