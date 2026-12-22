from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import RequestFactory, TestCase, override_settings
from django.template.loader import render_to_string

from apps.bookings.models import Booking
from .htmx import is_htmx
from apps.users.models import CustomUser, EmployeeProfile
from .models import GlobalSettings


class GlobalSettingsTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("settings-staff@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=self.staff, short_name="Settings")
        self.worker = CustomUser.objects.create_user("settings-worker@test.local", "password")
        EmployeeProfile.objects.create(user=self.worker, short_name="Worker")

    def test_load_returns_singleton_with_expected_defaults(self):
        settings_object = GlobalSettings.load()
        second_load = GlobalSettings.load()

        self.assertEqual(settings_object.pk, 1)
        self.assertEqual(second_load.pk, settings_object.pk)
        self.assertIsNone(settings_object.timekeeping_start_date)
        self.assertEqual(settings_object.default_weekly_hours, 40)
        self.assertEqual(settings_object.default_annual_vacation_days, 26)
        self.assertEqual(settings_object.default_max_days_month, 22)
        self.assertEqual(settings_object.default_max_consecutive_days, 5)
        self.assertEqual(settings_object.kitchen_thresholds, [[30, 1], [60, 2], [120, 3], [180, 4], [250, 5]])
        self.assertEqual(settings_object.double_service_guest_threshold, 150)
        self.assertEqual(settings_object.housekeeping_thresholds, [[0, 2], [40, 3], [80, 4], [120, 5]])
        self.assertTrue(settings_object.office_enabled)
        self.assertEqual(settings_object.office_weekday, 1)
        self.assertTrue(settings_object.laundry_enabled)
        self.assertEqual(settings_object.laundry_weekday, 1)
        self.assertTrue(settings_object.house_round_enabled)
        self.assertTrue(settings_object.staff_breakfast_enabled)

    def test_staff_can_update_settings_and_regular_employee_cannot_access_page(self):
        from django.urls import reverse

        url = reverse("global_settings")
        self.client.force_login(self.staff)
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Allgemeine Einstellungen")
        self.assertContains(page, "Standard-Wochenstunden")

        response = self.client.post(url, {
            "timekeeping_start_date": "2026-09-01", "default_weekly_hours": "37.50",
            "default_annual_vacation_days": "28", "default_max_days_month": "20",
            "default_max_consecutive_days": "4",
            "kitchen_thresholds": "30 → 1\n60 → 2\n120 → 3\n180 → 4\n250 → 5",
            "double_service_guest_threshold": "150",
            "housekeeping_thresholds": "0 → 2\n40 → 3\n80 → 4\n120 → 5",
            "office_enabled": "on", "office_weekday": "1",
            "laundry_enabled": "on", "laundry_weekday": "1",
            "house_round_enabled": "on", "staff_breakfast_enabled": "on",
            "task_label_P": "Garten", "role_label_FSJ": "Jahrespraktikant",
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Allgemeine Einstellungen wurden gespeichert.")
        settings_object = GlobalSettings.load()
        self.assertEqual(settings_object.timekeeping_start_date, date(2026, 9, 1))
        self.assertEqual(settings_object.default_weekly_hours, 37.5)
        self.assertEqual(settings_object.default_annual_vacation_days, 28)
        self.assertEqual(settings_object.default_max_days_month, 20)
        self.assertEqual(settings_object.default_max_consecutive_days, 4)
        self.assertEqual(settings_object.kitchen_thresholds, [[30, 1], [60, 2], [120, 3], [180, 4], [250, 5]])
        self.assertEqual(settings_object.office_weekday, 1)
        self.assertTrue(settings_object.laundry_enabled)
        self.assertEqual(settings_object.task_label_overrides, {"P": "Garten"})
        self.assertEqual(settings_object.role_label_overrides, {"FSJ": "Jahrespraktikant"})

        self.client.force_login(self.worker)
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 302)
        self.assertTrue(denied.url.startswith(reverse("login")))


class ConfigurableSolverDemandTests(TestCase):
    def setUp(self):
        self.day = date(2026, 1, 1)  # Donnerstag

    def _demand(self, guests, start_offset=-1, end_offset=1, **settings_changes):
        settings_object = GlobalSettings.load()
        for field, value in settings_changes.items():
            setattr(settings_object, field, value)
        booking = Booking(
            custom_name="Testgruppe",
            start_date=self.day + timedelta(days=start_offset),
            end_date=self.day + timedelta(days=end_offset),
            guest_count=guests,
            use_historical_recommendation=False,
        )
        from apps.common.services.solver_demand import ermittle_tages_bedarfe

        return ermittle_tages_bedarfe([self.day], [booking], settings_object=settings_object)[0][self.day.isoformat()]

    def test_guest_thresholds_and_recurring_weekdays_are_configurable(self):
        demand = self._demand(
            55,
            kitchen_thresholds=[[50, 2]],
            housekeeping_thresholds=[[0, 1], [50, 6]],
            office_weekday=3,
            laundry_weekday=3,
        )

        self.assertEqual(demand["K"], 2)
        self.assertIn("B_wochentag", demand)
        self.assertIn("W_Azubi", demand)

        housekeeping_demand = self._demand(
            55,
            end_offset=0,
            housekeeping_thresholds=[[0, 1], [50, 6]],
        )
        self.assertEqual(housekeeping_demand["H"], 6)

    def test_services_can_be_disabled_and_guest_threshold_controls_double_staffing(self):
        demand = self._demand(
            150,
            double_service_guest_threshold=100,
            laundry_enabled=False,
            office_enabled=False,
            house_round_enabled=False,
            staff_breakfast_enabled=False,
        )

        self.assertEqual(demand["S"], 2)
        self.assertEqual(demand["FD_ganztag"], 2)
        self.assertNotIn("M", demand)
        self.assertNotIn("Hausrunde", demand)
        self.assertNotIn("B_wochentag", demand)
        self.assertNotIn("W_Azubi", demand)

        from apps.common.services.solver_demand import ermittle_tages_bedarfe
        settings_object = GlobalSettings.load()
        settings_object.staff_breakfast_enabled = False
        self.assertNotIn("M", ermittle_tages_bedarfe([self.day], [], settings_object)[0][self.day.isoformat()])

    def test_uncovered_display_respects_disabled_optional_services(self):
        from apps.roster.services import compute_uncovered_for_day

        settings_object = GlobalSettings(
            office_enabled=False,
            laundry_enabled=False,
            house_round_enabled=False,
            staff_breakfast_enabled=False,
        )
        demand = {"M": 1, "Hausrunde": 1, "B_wochentag": 1, "W_Azubi": 1}

        self.assertEqual(compute_uncovered_for_day(demand, [], settings_object), [])


class DisplayLabelOverrideTests(TestCase):
    def test_service_and_role_labels_can_be_overridden_without_changing_codes(self):
        from apps.common.display_labels import role_display_label
        from apps.roster.services import describe_shift_for_employee, get_task_meta
        from apps.users.forms import EmployeeForm

        settings_object = GlobalSettings.load()
        settings_object.task_label_overrides = {"P": "Garten"}
        settings_object.role_label_overrides = {"FSJ": "Jahrespraktikant"}
        settings_object.save()

        self.assertIn(("P", "Garten", ""), get_task_meta(settings_object))
        self.assertEqual(describe_shift_for_employee("P", "P", False, settings_object)["headline"], "Garten")
        self.assertFalse(any(
            "Projektzeit" in detail
            for detail in describe_shift_for_employee("P", "P", False, settings_object)["details"]
        ))
        self.assertEqual(role_display_label("FSJ", "FSJ / BFD (100% Vollzeit)", settings_object), "Jahrespraktikant")

        form = EmployeeForm()
        self.assertIn(("P", "P – Garten"), form.fields["skills"].choices)
        self.assertIn(("FSJ", "Jahrespraktikant"), form.fields["role_type"].choices)

    def test_empty_overrides_keep_the_default_task_label(self):
        from apps.roster.services import get_task_meta

        self.assertIn(("P", "Projekt / Hausmeister", "Projektzeit / Hausmeister"), get_task_meta())


class SolverEmployeeAvailabilityTests(TestCase):
    def test_global_start_is_fallback_but_employee_dates_take_precedence(self):
        from apps.common.services.solver_engine import _employee_is_available_on

        settings_object = GlobalSettings.load()
        settings_object.timekeeping_start_date = date(2026, 12, 1)
        settings_object.save(update_fields=["timekeeping_start_date"])
        employee = EmployeeProfile(employment_end_date=date(2026, 12, 20))

        self.assertFalse(_employee_is_available_on(employee, date(2026, 11, 30), settings_object.timekeeping_start_date))
        self.assertTrue(_employee_is_available_on(employee, date(2026, 12, 1), settings_object.timekeeping_start_date))
        self.assertFalse(_employee_is_available_on(employee, date(2026, 12, 21), settings_object.timekeeping_start_date))

        employee.employment_start_date = date(2026, 11, 15)
        self.assertTrue(_employee_is_available_on(employee, date(2026, 11, 30), settings_object.timekeeping_start_date))


class PrivacyTests(TestCase):
    def test_privacy_is_public_and_contains_required_information(self):
        response = self.client.get("/datenschutz/")
        self.assertEqual(response.status_code, 200)
        for text in (
            "Dein Verein / Gästehaus",
            "auf einem Server des jeweiligen Betreibers",
            "Vor Produktiveinsatz an eigene Organisation anpassen!",
            "Dienstplan- und Verfügbarkeitsdaten",
            "Beschwerderecht",
        ):
            self.assertContains(response, text)
        self.assertNotContains(response, "Impressum")

    def test_email_base_contains_legal_links_and_trims_frontend_url_slash(self):
        for frontend_url in ("https://example.org/", "https://example.org", "https://example.org/app/"):
            with self.subTest(frontend_url=frontend_url):
                html = render_to_string("emails/base.html", {
                    "frontend_url": frontend_url,
                    "recipient_name": "Test",
                    "user": None,
                    "site_name": "DutyRoster",
                    "org_name": "Beispielverein",
                    "imprint_url": "https://example.org/imprint",
                })
                self.assertIn('href="https://example.org/imprint"', html)
                expected_url = frontend_url[:-1] if frontend_url.endswith("/") else frontend_url
                self.assertIn(f'href="{expected_url}/datenschutz/"', html)
        html_without_imprint = render_to_string("emails/base.html", {
            "frontend_url": "https://example.org/",
            "recipient_name": "Test",
            "user": None,
            "site_name": "DutyRoster",
            "org_name": "Beispielverein",
            "imprint_url": "",
        })
        self.assertNotIn("Impressum", html_without_imprint)
        self.assertNotIn("cut:'/'", html_without_imprint)


class PwaEndpointTests(TestCase):
    def test_manifest_is_public_and_contains_installation_metadata(self):
        import json

        response = self.client.get("/manifest.webmanifest")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        manifest = json.loads(response.content)
        self.assertEqual(manifest["name"], settings.SITE_NAME)
        self.assertEqual(manifest["id"], "/")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/home/")
        self.assertEqual(manifest["theme_color"], settings.BRAND_COLOR_600)
        self.assertEqual(manifest["background_color"], "#f8fafc")
        self.assertEqual(manifest["icons"][0]["src"], "/static/img/dutyroster-mark.svg")
        self.assertEqual(manifest["icons"][0]["type"], "image/svg+xml")

    def test_service_worker_is_public_and_does_not_intercept_or_cache_requests(self):
        response = self.client.get("/sw.js")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("application/javascript"))
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertNotIn("respondWith", response.content.decode())
        self.assertNotIn("caches.", response.content.decode())

    def test_service_worker_handles_push_and_notification_click(self):
        response = self.client.get("/sw.js")
        script = response.content.decode()

        self.assertIn("self.addEventListener('push'", script)
        self.assertIn("event.waitUntil(self.registration.showNotification(title, options))", script)
        self.assertIn("/static/img/dutyroster-mark.svg", script)
        self.assertIn("self.addEventListener('notificationclick'", script)

    def test_base_head_links_pwa_metadata_and_service_worker(self):
        from django.urls import reverse

        self.client.force_login(CustomUser.objects.create_user("pwa-user@test.local", "password"))
        response = self.client.get(reverse("home"))

        self.assertContains(response, f'<meta name="theme-color" content="{settings.BRAND_COLOR_600}">', html=True)
        self.assertContains(response, '<meta name="apple-mobile-web-app-capable" content="yes">', html=True)
        self.assertContains(response, '<link rel="manifest" href="/manifest.webmanifest">', html=True)
        self.assertContains(response, '<link rel="apple-touch-icon" href="/static/img/dutyroster-mark.svg">', html=True)
        self.assertContains(response, "navigator.serviceWorker.register('/sw.js'")


class PushSubscriptionEndpointTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user("push-user@test.local", "password")
        self.client.force_login(self.user)

    def test_endpoints_require_login_and_post(self):
        from django.test import Client

        urls = ("/push/subscribe/", "/push/unsubscribe/", "/push/test/")
        self.client.logout()
        for url in urls:
            with self.subTest(url=url, state="anonymous"):
                response = self.client.post(url, data="{}", content_type="application/json")
                self.assertEqual(response.status_code, 302)
        self.client.force_login(self.user)
        for url in urls:
            with self.subTest(url=url, state="method"):
                self.assertEqual(self.client.get(url).status_code, 405)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        for url in urls:
            with self.subTest(url=url, state="csrf"):
                response = csrf_client.post(url, data="{}", content_type="application/json")
                self.assertEqual(response.status_code, 403)

    def test_subscribe_creates_and_updates_subscription(self):
        import json

        from apps.common.models import PushSubscription

        payload = {
            "endpoint": "https://push.example.test/device-1",
            "keys": {"p256dh": "public-key", "auth": "auth-secret"},
            "device_label": "iPhone",
        }
        response = self.client.post("/push/subscribe/", data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        subscription = PushSubscription.objects.get(endpoint=payload["endpoint"])
        self.assertEqual(subscription.user, self.user)
        self.assertEqual(subscription.device_label, "iPhone")

        payload["keys"] = {"p256dh": "updated-key", "auth": "updated-auth"}
        response = self.client.post("/push/subscribe/", data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PushSubscription.objects.count(), 1)
        subscription.refresh_from_db()
        self.assertEqual(subscription.p256dh, "updated-key")
        self.assertEqual(subscription.auth, "updated-auth")

    def test_subscribe_rejects_malformed_subscription_data(self):
        response = self.client.post("/push/subscribe/", data="{", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_unsubscribe_only_removes_the_current_users_device(self):
        import json

        from apps.common.models import PushSubscription

        own = PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/own", p256dh="key", auth="auth",
        )
        other = CustomUser.objects.create_user("other-push@test.local", "password")
        PushSubscription.objects.create(
            user=other, endpoint="https://push.example.test/other", p256dh="key", auth="auth",
        )

        malformed = self.client.post(
            "/push/unsubscribe/", data=json.dumps({"subscription": "invalid"}),
            content_type="application/json",
        )
        self.assertEqual(malformed.status_code, 400)
        invalid_json = self.client.post("/push/unsubscribe/", data="{", content_type="application/json")
        self.assertEqual(invalid_json.status_code, 400)

        response = self.client.post(
            "/push/unsubscribe/", data=json.dumps({"endpoint": other.push_subscriptions.get().endpoint}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(PushSubscription.objects.filter(pk=other.push_subscriptions.get().pk).exists())

        response = self.client.post(
            "/push/unsubscribe/", data=json.dumps({"endpoint": own.endpoint}), content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PushSubscription.objects.filter(pk=own.pk).exists())

    def test_test_push_sends_when_vapid_is_configured(self):
        from unittest.mock import patch

        from django.test import override_settings
        from apps.common.models import PushSubscription

        PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/test", p256dh="key", auth="auth",
        )
        vapid_instance = object()
        with override_settings(VAPID_PUBLIC_KEY="public", VAPID_PRIVATE_KEY="private"):
            with patch("apps.common.notifications.Vapid.from_string", return_value=vapid_instance):
                with patch("apps.common.notifications.webpush") as mocked_webpush:
                    response = self.client.post("/push/test/", data="{}", content_type="application/json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sent"], 1)
        self.assertEqual(mocked_webpush.call_args.kwargs["timeout"], 5)
        self.assertEqual(mocked_webpush.call_args.kwargs["ttl"], 86400)
        self.assertIs(mocked_webpush.call_args.kwargs["vapid_private_key"], vapid_instance)

    def test_pem_vapid_key_is_normalized_and_loaded_as_pem(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from django.test import override_settings
        from py_vapid import Vapid

        from apps.common.notifications import _load_vapid_instance

        private_key = ec.generate_private_key(ec.SECP256R1())
        pem_lines = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("utf-8").splitlines()
        pem_key = '"' + "\\n".join([pem_lines[0], *(f" {line} " for line in pem_lines[1:-1]), pem_lines[-1]]) + '"'
        with override_settings(VAPID_PRIVATE_KEY=pem_key):
            vapid_instance = _load_vapid_instance()

        self.assertIsInstance(vapid_instance, Vapid)

    def test_test_push_returns_clear_error_when_delivery_fails(self):
        from unittest.mock import patch

        from django.test import override_settings
        from apps.common.models import PushSubscription

        PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/failing", p256dh="key", auth="auth",
        )
        with override_settings(VAPID_PUBLIC_KEY="public", VAPID_PRIVATE_KEY="private"):
            with patch("apps.common.notifications.Vapid.from_string", side_effect=ValueError("invalid key")):
                response = self.client.post("/push/test/", data="{}", content_type="application/json")

        self.assertEqual(response.status_code, 502)
        self.assertIn("VAPID", response.json()["error"])


class WorkingAssignmentTests(TestCase):
    def test_external_work_is_counted_as_a_scheduled_day(self):
        from types import SimpleNamespace
        from apps.common.notifications import is_working_assignment

        self.assertTrue(is_working_assignment(SimpleNamespace(slot1="A", slot2="-")))
        self.assertTrue(is_working_assignment(SimpleNamespace(slot1="-", slot2="A")))


class FullSiteRouteSmokeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from datetime import date, timedelta
        from django.utils import timezone
        from apps.absences.models import AbsenceRequest, OpenShiftGap, ReplacementRequest
        from apps.bookings.models import Booking, GroupProfile, PastStay
        from apps.roster.models import MonthlyRoster
        from apps.timekeeping.models import TimeEntry

        cls.staff = CustomUser.objects.create_user("leitung-smoke@example.test", "password", is_staff=True)
        cls.staff_profile = EmployeeProfile.objects.create(user=cls.staff, short_name="Leitung", role_type="FEST")
        cls.worker = CustomUser.objects.create_user("fsj-smoke@example.test", "password")
        cls.worker_profile = EmployeeProfile.objects.create(user=cls.worker, short_name="FSJ", role_type="FSJ")
        cls.ferie = CustomUser.objects.create_user("ferie-smoke@example.test", "password")
        cls.ferie_profile = EmployeeProfile.objects.create(user=cls.ferie, short_name="Ferie", role_type="FERIE")
        cls.today = timezone.localdate()
        cls.group = GroupProfile.objects.create(name="Smoke-Gruppe", aliases=["Smoke"])
        PastStay.objects.create(group=cls.group, year=2024, guest_count=12, k_count=1, s_count=1, h_count=1)
        cls.booking = Booking.objects.create(group_profile=cls.group, custom_name="Smoke-Aufenthalt", start_date=cls.today+timedelta(days=5), end_date=cls.today+timedelta(days=7), guest_count=12)
        cls.ferie_profile.availability_periods = [{"start": cls.today.isoformat(), "end": (cls.today + timedelta(days=30)).isoformat()}]
        cls.ferie_profile.save(update_fields=["availability_periods"])
        cls.booking.start_date = cls.today + timedelta(days=5)
        cls.booking.end_date = cls.today + timedelta(days=7)
        cls.booking.save(update_fields=["start_date", "end_date"])
        cls.past_booking = Booking.objects.create(group_profile=cls.group, custom_name="Vergangener Aufenthalt", start_date=cls.today-timedelta(days=7), end_date=cls.today-timedelta(days=5), guest_count=12)
        cls.roster = MonthlyRoster.objects.create(year=cls.today.year, month=cls.today.month, status="READY", is_published=True)
        from apps.roster.models import DailyShiftAssignment
        DailyShiftAssignment.objects.create(roster=cls.roster, employee=cls.ferie_profile, date=cls.today, slot1="FD", slot2="-")
        cls.absence = AbsenceRequest.objects.create(employee=cls.worker_profile, absence_type="U", start_date=date.today()+timedelta(days=10), end_date=date.today()+timedelta(days=11), status="PENDING")
        cls.entry = TimeEntry.objects.create(employee=cls.worker_profile, clock_in=timezone.now()-timedelta(hours=2))
        gap = OpenShiftGap.objects.create(roster=cls.roster, date=date.today()+timedelta(days=15), source_type="UNCOVERED", missing_slot1="K", missing_slot2="-")
        cls.replacement = ReplacementRequest.objects.create(gap=gap, employee=cls.worker_profile)

    def test_public_and_staff_only_access(self):
        from django.urls import reverse
        for name, args in [("login", ()), ("password_reset", ()), ("privacy", ()), ("replacement_magic", (self.replacement.token,))]:
            with self.subTest(name=name): self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)
        for name in ("home", "profile", "timekeeping_overview", "absence_board", "booking_list", "employee_list", "global_settings"):
            with self.subTest(name=name): self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_worker_and_ferie_permissions(self):
        from django.urls import reverse
        self.client.force_login(self.worker)
        for name, args in [("home", ()), ("profile", ()), ("password_change", ()), ("timekeeping_overview", ()), ("absence_board", ()), ("sick_leave", ()), ("monatsplan_ansicht", (self.roster.year, self.roster.month))]:
            with self.subTest(name=name): self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)
        for name, args in [("employee_list", ()), ("employee_detail", (self.worker_profile.pk,)), ("employee_edit", (self.worker_profile.pk,)), ("booking_list", ()), ("booking_year_plan", ()), ("booking_month_import", ()), ("group_list", ()), ("group_detail", (self.group.pk,)), ("availability_overview", ()), ("employee_time_detail", (self.worker_profile.pk,))]:
            with self.subTest(denied=name): self.assertIn(self.client.get(reverse(name, args=args)).status_code, (302, 403))
        self.client.force_login(self.ferie)
        self.assertEqual(self.client.get(reverse("availability_periods")).status_code, 200)
        self.assertEqual(self.client.get(reverse("monatsplan_ansicht", args=[self.roster.year, self.roster.month])).status_code, 200)

    def test_install_guide_renders_on_full_home_and_profile_routes(self):
        from django.urls import reverse

        self.client.force_login(self.worker)

        home = self.client.get(reverse("home"))
        profile = self.client.get(reverse("profile"))

        self.assertContains(home, 'data-pwa-install-guide="home"')
        self.assertContains(profile, 'data-pwa-install-guide="profile"')

    def test_employee_simple_mode_toggle_route_is_available_to_logged_in_worker(self):
        from django.urls import reverse

        self.client.force_login(self.worker)
        response = self.client.post(reverse("simple_mode_toggle"), {"next": reverse("home")})

        self.assertRedirects(response, reverse("home"))
        self.worker_profile.refresh_from_db()
        self.assertTrue(self.worker_profile.simple_mode)

    def test_staff_get_routes_render(self):
        from unittest.mock import patch
        from django.urls import reverse
        self.client.force_login(self.staff)
        routes = [("home",()),("profile",()),("password_change",()),("availability_overview",()),("employee_list",()),("employee_detail",(self.worker_profile.pk,)),("employee_create",()),("employee_edit",(self.worker_profile.pk,)),("booking_list",()),("booking_year_plan",()),("booking_month_import",()),("booking_create",()),("booking_edit",(self.booking.pk,)),("booking_history_review",(self.past_booking.pk,)),("group_list",()),("group_create",()),("group_detail",(self.group.pk,)),("timekeeping_overview",()),("employee_time_detail",(self.worker_profile.pk,)),("time_entry_create",()),("time_entry_edit",(self.entry.pk,)),("absence_board",()),("sick_leave",()),("absence_list",()),("absence_create",()),("absence_edit",(self.absence.pk,)),("global_settings",()),("monatsplan_ansicht",(self.roster.year,self.roster.month)),("roster_table_refresh",(self.roster.year,self.roster.month)),("roster_status_api",(self.roster.year,self.roster.month))]
        with patch("apps.roster.views.ermittle_tages_bedarfe", return_value=({}, {})), patch("apps.roster.services.compute_uncovered_for_day", return_value=[]):
            for name, args in routes:
                url = reverse(name, args=args)
                with self.subTest(url=url): self.assertEqual(self.client.get(url).status_code, 200)


class OpenShiftGapTemplateTests(TestCase):
    def test_uncovered_gap_is_separate_from_sick_leave_banner_on_dashboard_and_roster(self):
        from datetime import timedelta
        from django.utils import timezone
        from django.urls import reverse
        from apps.absences.models import OpenShiftGap
        from apps.roster.models import MonthlyRoster

        user = CustomUser.objects.create_user("gap-test@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=user, short_name="Staff")
        gap_date = timezone.localdate() + timedelta(days=1)
        roster = MonthlyRoster.objects.create(year=gap_date.year, month=gap_date.month)
        gap = OpenShiftGap.objects.create(
            roster=roster, date=gap_date, source_type="UNCOVERED",
            original_employee=None, missing_slot1="K", missing_slot2="-",
        )
        self.client.force_login(user)

        dashboard = self.client.get("/home/")
        self.assertNotContains(dashboard, "Offene Krankheitslücken")
        self.assertContains(dashboard, "Laufende Anfragen für offene Schichten")
        plan = self.client.get(reverse("monatsplan_ansicht", args=[roster.year, roster.month]))
        self.assertNotContains(plan, "Offene Krankheitslücken in diesem Monat")
        self.assertContains(plan, "Laufende Anfragen für offene Schichten")
        self.assertContains(plan, gap.display_shift)


class HtmxFoundationTests(TestCase):
    def test_is_htmx_recognizes_only_htmx_requests(self):
        factory = RequestFactory()
        self.assertFalse(is_htmx(factory.post("/")))
        self.assertTrue(is_htmx(factory.post("/", HTTP_HX_REQUEST="true")))

    def test_base_has_transitions_toast_listener_and_two_badges(self):
        user = CustomUser.objects.create_user("staff@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=user, short_name="Staff")
        request = RequestFactory().get("/")
        request.user = user
        html = render_to_string("base.html", {"user": user, "pending_absences_count": 2}, request=request)
        self.assertIn("@view-transition { navigation: auto; }", html)
        self.assertIn("app:toast", html)
        self.assertIn("__appHtmxListenersBound", html)
        self.assertIn("if (!window.__appHtmxListenersBound)", html)
        self.assertIn("URGENT_DELAY_MS = TOAST_DELAY_MS * 2", html)
        self.assertIn("htmx:oobAfterSwap", html)
        self.assertIn("consumePendingToast", html)
        self.assertIn("pendingToast", html)
        self.assertIn("_rosterStatusTimer", html)
        self.assertIn('id="pending-absences-badge-desktop"', html)
        self.assertIn('id="pending-absences-badge-mobile"', html)
        self.assertIn('id="htmx-progress"', html)
        self.assertIn("navigation-feedback.js", html)

    def test_base_uses_cdn_tailwind_fallback_without_compiled_css(self):
        request = RequestFactory().get("/")
        request.user = CustomUser()
        with TemporaryDirectory() as temp_dir:
            with override_settings(DEBUG=True, BASE_DIR=Path(temp_dir)):
                html = render_to_string("base.html", {"user": request.user, "debug": True}, request=request)

        self.assertNotIn('href="/static/css/app.css"', html)
        self.assertIn('<script src="https://cdn.tailwindcss.com/3.4.17"></script>', html)
        self.assertIn("tailwind.config =", html)

    def test_simple_mode_bottom_navigation_has_immediate_feedback_and_extra_space(self):
        user = CustomUser.objects.create_user("simple-nav@test.local", "password")
        EmployeeProfile.objects.create(user=user, short_name="Simple")
        request = RequestFactory().get("/")
        request.user = user
        html = render_to_string("base.html", {"user": user, "simple_mode_active": True}, request=request)

        self.assertEqual(html.count("data-simple-bottom-tab"), 4)
        self.assertIn("pb-32", html)

    def test_staff_navigation_has_mobile_settings_svg_icons_and_legal_footer(self):
        from django.urls import reverse

        user = CustomUser.objects.create_user("navigation@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=user, short_name="Navigation")
        request = RequestFactory().get(reverse("global_settings"))
        request.user = user
        with override_settings(IMPRINT_URL="https://example.org/imprint"):
            html = render_to_string("base.html", {"user": user}, request=request)
        without_imprint = render_to_string("base.html", {"user": user}, request=request)

        self.assertIn("MEIN BEREICH", html)
        self.assertIn("VERWALTUNG", html)
        self.assertIn(f'href="{reverse("global_settings")}"', html)
        self.assertIn('aria-label="Mobile Navigation"', html)
        self.assertIn('class="h-5 w-5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor"', html)
        self.assertIn('class="mt-auto border-t border-slate-200 px-4 py-4 text-center text-xs text-slate-400"', html)
        self.assertIn('href="https://example.org/imprint"', html)
        self.assertIn('target="_blank" rel="noopener noreferrer" hx-boost="false"', html)
        self.assertIn('<main class="flex-1">', html)
        self.assertNotIn("Impressum", without_imprint)

        mobile_navigation = html.split('aria-label="Mobile Navigation">', 1)[1].split("</nav>", 1)[0]
        for symbol in ("⌂", "♡", "⚙", "↪", "▦", "▣", "◷", "◇", "＋", "♙", "▤"):
            with self.subTest(symbol=symbol):
                self.assertNotIn(symbol, mobile_navigation)

    def test_base_renders_error_and_warning_messages_as_alert_toasts(self):
        from django.contrib.messages import constants
        from django.contrib.messages.storage.base import Message

        user = CustomUser.objects.create_user("toast@test.local", "password")
        request = RequestFactory().get("/")
        request.user = user
        request._messages = type("MessageStorage", (), {
            "__iter__": lambda self: iter([
                Message(constants.ERROR, "Fehler beim Speichern."),
                Message(constants.WARNING, "Achtung."),
            ])
        })()
        html = render_to_string("base.html", {"user": user}, request=request)
        self.assertIn('data-toast-type="error"', html)
        self.assertIn('data-toast-type="warning"', html)
        self.assertEqual(html.count('role="alert"'), 2)
        self.assertEqual(html.count('class="toast-close'), 2)
        self.assertIn("Fehler beim Speichern.", html)
        self.assertIn("Achtung.", html)


class ProductionSettingsTests(TestCase):
    def test_base_uses_local_htmx(self):
        request = RequestFactory().get("/")
        request.user = CustomUser()
        html = render_to_string("base.html", {"user": request.user}, request=request)
        self.assertIn("js/htmx.min.js", html)
        self.assertNotIn("unpkg.com", html)

    def test_prod_settings_require_secure_secret_key_and_enable_https_flags(self):
        import importlib
        import os
        from unittest.mock import patch
        from django.core.exceptions import ImproperlyConfigured
        import config.settings as settings_mod

        try:
            with patch.dict(os.environ, {"DEBUG": "False", "SECRET_KEY": "django-insecure-test"}, clear=False):
                with self.assertRaises(ImproperlyConfigured):
                    importlib.reload(settings_mod)

            with patch.dict(
                os.environ,
                {
                    "DEBUG": "False",
                    "SECRET_KEY": "prod-secret-key-value-xyz",
                    "ALLOWED_HOSTS": "dienstplan.example.de, www.dienstplan.example.de",
                    "CSRF_TRUSTED_ORIGINS": "https://dienstplan.example.de",
                },
                clear=False,
            ):
                reloaded = importlib.reload(settings_mod)
                self.assertFalse(reloaded.DEBUG)
                self.assertEqual(reloaded.ALLOWED_HOSTS, ["dienstplan.example.de", "www.dienstplan.example.de"])
                self.assertEqual(reloaded.CSRF_TRUSTED_ORIGINS, ["https://dienstplan.example.de"])
                self.assertEqual(reloaded.SECURE_PROXY_SSL_HEADER, ("HTTP_X_FORWARDED_PROTO", "https"))
                self.assertTrue(reloaded.SESSION_COOKIE_SECURE)
                self.assertTrue(reloaded.CSRF_COOKIE_SECURE)
                self.assertFalse(reloaded.SECURE_SSL_REDIRECT)
                self.assertEqual(reloaded.MIDDLEWARE[1], "whitenoise.middleware.WhiteNoiseMiddleware")
        finally:
            for attr in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_SSL_REDIRECT"):
                if hasattr(settings_mod, attr):
                    delattr(settings_mod, attr)
            importlib.reload(settings_mod)

    def test_database_url_switches_between_postgres_and_sqlite_fallback(self):
        import importlib
        import os
        from unittest.mock import patch
        import config.settings as settings_mod

        try:
            with patch.dict(os.environ, {"DATABASE_URL": "postgres://user:pass@db:5432/dutyroster"}, clear=False):
                reloaded = importlib.reload(settings_mod)
                self.assertEqual(reloaded.DATABASES["default"]["ENGINE"], "django.db.backends.postgresql")
                self.assertEqual(reloaded.DATABASES["default"]["NAME"], "dutyroster")
                self.assertEqual(reloaded.DATABASES["default"]["HOST"], "db")
                self.assertEqual(reloaded.DATABASES["default"]["CONN_MAX_AGE"], 600)

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DATABASE_URL", None)
                reloaded = importlib.reload(settings_mod)
                self.assertEqual(reloaded.DATABASES["default"]["ENGINE"], "django.db.backends.sqlite3")
        finally:
            importlib.reload(settings_mod)


class PushDeliveryTests(TestCase):
    @override_settings(
        TESTING=True,
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_ADMIN_EMAIL="mailto:push@example.test",
    )
    def test_send_push_uses_fresh_vapid_claims_for_each_device(self):
        from unittest.mock import patch

        from apps.common.models import PushSubscription
        from apps.common.notifications import send_push_to_user

        user = CustomUser.objects.create_user("multi-device-push@test.local", "password")
        PushSubscription.objects.create(
            user=user,
            endpoint="https://web.push.apple.com/device",
            p256dh="apple-key",
            auth="apple-auth",
        )
        PushSubscription.objects.create(
            user=user,
            endpoint="https://fcm.googleapis.com/device",
            p256dh="google-key",
            auth="google-auth",
        )

        def mutate_vapid_claims(**kwargs):
            endpoint = kwargs["subscription_info"]["endpoint"]
            kwargs["vapid_claims"]["aud"] = endpoint.split("/device", 1)[0]

        with patch("apps.common.notifications.Vapid.from_string", return_value=object()):
            with patch("apps.common.notifications.webpush", side_effect=mutate_vapid_claims) as mocked_push:
                delivered = send_push_to_user(user, "Titel", "Nachricht")

        self.assertEqual(delivered, 2)
        self.assertEqual(mocked_push.call_count, 2)
        first_call, second_call = mocked_push.call_args_list
        first_claims = first_call.kwargs["vapid_claims"]
        second_claims = second_call.kwargs["vapid_claims"]
        self.assertIsNot(first_claims, second_claims)
        self.assertEqual(first_claims["aud"], "https://web.push.apple.com")
        self.assertEqual(second_claims["aud"], "https://fcm.googleapis.com")
        self.assertEqual(first_claims["sub"], "mailto:push@example.test")
        self.assertEqual(second_claims["sub"], "mailto:push@example.test")
        self.assertEqual(first_call.kwargs["ttl"], 86400)
        self.assertEqual(second_call.kwargs["ttl"], 86400)
