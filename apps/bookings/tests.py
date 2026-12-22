from datetime import date, datetime, time, timedelta
from io import StringIO

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch
import json
import tempfile
from pathlib import Path

from django.core.management import call_command

from apps.users.models import CustomUser, EmployeeProfile
from apps.bookings.models import Booking, BookingLink, GroupProfile, PastStay
from apps.common.services.solver_service import berechne_monatsplan_in_db
from apps.common.services.solver_demand import ermittle_tages_bedarfe
from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.timekeeping.models import TimeEntry

class PastStayFormRoundtripTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("paststay-roundtrip@test.local", "password", is_staff=True)
        self.client.force_login(self.staff)
        self.group = GroupProfile.objects.create(name="Aufenthaltsrunde")

    def test_paststay_create_and_edit_roundtrip_saves_h_count_and_other_fields(self):
        create_data = {
            "stay-year": "2023", "stay-guest_count": "68", "stay-k_count": "5", "stay-s_count": "3",
            "stay-h_count": "4", "stay-arrival_meal": "FR", "stay-departure_meal": "AE",
            "stay-stay_notes": "Viele Familien; vegetarisch",
        }
        response = self.client.post(reverse("paststay_create", args=[self.group.pk]), create_data)
        self.assertEqual(response.status_code, 302)
        stay = PastStay.objects.get(group=self.group)
        stay.refresh_from_db()
        self.assertEqual((stay.year, stay.guest_count, stay.k_count, stay.s_count, stay.h_count), (2023, 68, 5, 3, 4))
        self.assertEqual((stay.arrival_meal, stay.departure_meal, stay.stay_notes),
                         ("FR", "AE", "Viele Familien; vegetarisch"))

        edit_data = {"stay-year": "2022", "stay-guest_count": "72", "stay-k_count": "6", "stay-s_count": "2",
                     "stay-h_count": "7", "stay-arrival_meal": "ME", "stay-departure_meal": "FR",
                     "stay-stay_notes": "Aktualisierte Notiz"}
        response = self.client.post(reverse("paststay_edit", args=[self.group.pk, stay.pk]), edit_data)
        self.assertEqual(response.status_code, 302)
        stay.refresh_from_db()
        self.assertEqual((stay.year, stay.guest_count, stay.k_count, stay.s_count, stay.h_count), (2022, 72, 6, 2, 7))
        self.assertEqual((stay.arrival_meal, stay.departure_meal, stay.stay_notes),
                         ("ME", "FR", "Aktualisierte Notiz"))


class PastStayImportTests(TestCase):
    def test_import_saves_h_count_and_updates_existing_stay(self):
        group = GroupProfile.objects.create(name="Importgruppe")
        existing = PastStay.objects.create(
            group=group, year=2024, guest_count=40, k_count=2, s_count=1,
            h_count=None,
        )
        data = {"Importgruppe": {"stays": [{
            "year": 2024, "guest_count": 40, "k_count": 2,
            "s_count": 1, "h_count": 3,
        }]}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stays.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            call_command("import_past_stays", str(path), stdout=None)
        existing.refresh_from_db()
        self.assertEqual(existing.h_count, 3)


class SeedDemoCommandTests(TestCase):
    @patch("apps.bookings.management.commands.seed_demo.timezone.localdate", return_value=date(2026, 12, 22))
    def test_seed_demo_creates_fake_data_idempotently(self, _mock_localdate):
        call_command("seed_demo", stdout=StringIO())
        call_command("seed_demo", stdout=StringIO())

        self.assertEqual(CustomUser.objects.count(), 14)
        self.assertEqual(EmployeeProfile.objects.count(), 14)
        self.assertEqual(GroupProfile.objects.count(), 4)
        self.assertEqual(PastStay.objects.count(), 4)
        self.assertEqual(Booking.objects.filter(custom_name__startswith="Demo:").count(), 4)
        self.assertTrue(all(email.endswith("@example.org") for email in CustomUser.objects.values_list("email", flat=True)))
        self.assertTrue(CustomUser.objects.get(email="leitung@example.org").is_superuser)

        eva = EmployeeProfile.objects.get(user__email="eva@example.org")
        self.assertEqual((eva.role_type, eva.weekly_hours, eva.skills, eva.preferences),
                         ("CHEF", 32, ["KL", "K", "B", "P_gruen", "FD"], {"FD": 25}))
        jonas = EmployeeProfile.objects.get(user__email="jonas@example.org")
        self.assertTrue({"KL", "HL", "HR", "K", "H", "FD"}.issubset(jonas.skills))
        self.assertFalse(jonas.can_m)
        self.assertEqual(sum("KL" in employee.skills for employee in EmployeeProfile.objects.all()), 5)

        stay = PastStay.objects.get(group__name="Vereinsfreizeit")
        self.assertEqual((stay.guest_count, stay.k_count, stay.s_count, stay.h_count), (86, 2, 1, 4))
        booking = Booking.objects.get(custom_name="Demo: Vereinsfreizeit")
        self.assertEqual((booking.start_date, booking.end_date), (date(2027, 1, 18), date(2027, 1, 21)))
        self.assertNotEqual(booking.info_text, "Beispielbuchung – frei erfundene Daten")

    @patch("apps.bookings.management.commands.seed_demo.timezone.localdate", return_value=date(2026, 12, 22))
    def test_seed_demo_fully_covers_january_2027_and_keeps_leitung_off_duty(self, _mock_localdate):
        call_command("seed_demo", stdout=StringIO())

        success, message = berechne_monatsplan_in_db(2027, 1)

        self.assertTrue(success, message)
        roster = MonthlyRoster.objects.get(year=2027, month=1)
        self.assertEqual(roster.error_message, "")
        self.assertEqual(roster.shifts.count(), EmployeeProfile.objects.count() * 31)
        leitung = EmployeeProfile.objects.get(user__email="leitung@example.org")
        self.assertFalse(leitung.skills)
        self.assertFalse(roster.shifts.filter(employee=leitung).exclude(slot1="-", slot2="-", has_m=False).exists())


class BookingYearPlanTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("year-plan@test.local", "password", is_staff=True)
        self.client.force_login(self.staff)

    def test_year_plan_requires_staff(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("booking_year_plan")).status_code, 302)

    def test_year_spanning_booking_appears_across_months(self):
        Booking.objects.create(custom_name="Silvesterfreizeit", start_date=date(2025, 12, 30), end_date=date(2026, 1, 3), guest_count=42)
        response = self.client.get(reverse("booking_year_plan"), {"year": "2026"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Silvesterfreizeit")
        self.assertContains(response, "42 Gäste")
        self.assertEqual(response.context["booking_count"], 1)
        self.assertEqual(response.context["occupied_days"], 3)

    def test_matrix_rows_and_booking_dates_match_their_month_and_day(self):
        Booking.objects.create(custom_name="Märzfreizeit", start_date=date(2026, 3, 5), end_date=date(2026, 3, 7), guest_count=24)
        response = self.client.get(reverse("booking_year_plan"), {"year": "2026"})
        self.assertEqual(response.status_code, 200)
        rows = response.context["rows"]
        self.assertEqual(len(rows), 31)
        self.assertEqual([cell["day"] for cell in rows[0]["cells"]], [1] * 12)
        self.assertTrue(rows[0]["cells"][0]["valid"])
        self.assertEqual(rows[1]["cells"][0]["date"], date(2026, 1, 2))
        self.assertEqual(rows[14]["cells"][0]["date"], date(2026, 1, 15))
        self.assertFalse(rows[29]["cells"][1]["valid"])
        self.assertEqual(rows[14]["cells"][1]["date"], date(2026, 2, 15))
        for row_number in (4, 5, 6):
            self.assertEqual([booking.custom_name for booking in rows[row_number]["cells"][2]["bookings"]], ["Märzfreizeit"])
        for row_number in (0, 19):
            self.assertEqual(rows[row_number]["cells"][2]["bookings"], [])
        self.assertContains(response, "Do 1")
        self.assertContains(response, "Fr 2")
        self.assertContains(response, "So 15")
        self.assertContains(response, "Märzfreizeit")

    def test_booking_colors_rotate_and_overlap_and_boundaries_are_marked(self):
        first = Booking.objects.create(custom_name="Erste", start_date=date(2026, 5, 10), end_date=date(2026, 5, 12), guest_count=120)
        second = Booking.objects.create(custom_name="Zweite", start_date=date(2026, 5, 12), end_date=date(2026, 5, 14), guest_count=25)
        response = self.client.get(reverse("booking_year_plan"), {"year": "2026"})
        self.assertEqual(response.status_code, 200)
        rows = response.context["rows"]
        may10 = rows[9]["cells"][4]
        may12 = rows[11]["cells"][4]
        may14 = rows[13]["cells"][4]
        self.assertEqual(may10["bookings"][0].year_plan_color, "sky")
        self.assertTrue(may10["starts_booking"])
        self.assertEqual(may12["bookings"][0].year_plan_color, "sky")
        self.assertEqual(may12["bookings"][1].year_plan_color, "emerald")
        self.assertTrue(may12["overlap"])
        self.assertTrue(may12["starts_booking"])
        self.assertTrue(may12["ends_booking"])
        self.assertTrue(may14["ends_booking"])
        self.assertContains(response, "bg-red-100 text-red-900")
        self.assertContains(response, "ring-primary-600")
        self.assertContains(response, "bg-orange-200 text-orange-900")

    def test_create_form_uses_valid_start_date_query_parameter(self):
        response = self.client.get(reverse("booking_create"), {"start_date": "2026-04-12"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].initial["start_date"], date(2026, 4, 12))


class BookingLinkFormViewTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("links-staff@test.local", "password", is_staff=True)
        self.client.force_login(self.staff)
        self.url = reverse("booking_create")
        self.data = {
            "custom_name": "Sommerlager", "start_date": "2026-07-01", "end_date": "2026-07-04",
            "guest_count": "20", "links-TOTAL_FORMS": "2", "links-INITIAL_FORMS": "0",
            "links-MIN_NUM_FORMS": "0", "links-MAX_NUM_FORMS": "100",
            "links-0-title": "Zimmerplan", "links-0-url": "https://cloud.example/rooms",
            "links-1-title": "Programm", "links-1-url": "http://cloud.example/program",
        }

    def test_booking_create_and_edit_roundtrip_saves_all_fields_and_links(self):
        self.client.force_login(self.staff)
        group = GroupProfile.objects.create(name="Rundlaufgruppe")
        start = date(2026, 8, 3)
        management = {"links-TOTAL_FORMS": "1", "links-INITIAL_FORMS": "0", "links-MIN_NUM_FORMS": "0", "links-MAX_NUM_FORMS": "100"}
        create_data = {
            "group_profile": group.pk, "custom_name": "Sommerbegegnung", "start_date": start.isoformat(),
            "end_date": "2026-08-08", "guest_count": 47, "use_historical_recommendation": "",
            "arrival_meal": "ME", "departure_meal": "AE", "info_text": "Bitte Allergien beachten",
            **management, "links-0-title": "Plan", "links-0-url": "https://example.test/plan",
        }
        response = self.client.post(self.url, create_data)
        self.assertEqual(response.status_code, 302)
        booking = Booking.objects.get(custom_name="Sommerbegegnung")
        booking.refresh_from_db()
        self.assertEqual((booking.group_profile, booking.start_date, booking.end_date, booking.guest_count),
                         (group, start, date(2026, 8, 8), 47))
        self.assertFalse(booking.use_historical_recommendation)
        self.assertEqual((booking.arrival_meal, booking.departure_meal, booking.info_text),
                         ("ME", "AE", "Bitte Allergien beachten"))
        link = BookingLink.objects.get(booking=booking)
        self.assertEqual((link.title, link.url), ("Plan", "https://example.test/plan"))

        edit_data = {**create_data, "custom_name": "Sommerfreizeit aktualisiert", "guest_count": 53,
                     "use_historical_recommendation": "on", "arrival_meal": "FR", "departure_meal": "ME",
                     "info_text": "Geänderte Info", "links-TOTAL_FORMS": "1", "links-INITIAL_FORMS": "1",
                     "links-0-id": str(link.pk), "links-0-title": "Neuer Plan", "links-0-url": "https://example.test/new-plan"}
        response = self.client.post(reverse("booking_edit", args=[booking.pk]), edit_data)
        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        link.refresh_from_db()
        self.assertEqual((booking.custom_name, booking.guest_count, booking.use_historical_recommendation),
                         ("Sommerfreizeit aktualisiert", 53, True))
        self.assertEqual((booking.arrival_meal, booking.departure_meal, booking.info_text),
                         ("FR", "ME", "Geänderte Info"))
        self.assertEqual((link.title, link.url), ("Neuer Plan", "https://example.test/new-plan"))

    def test_create_update_and_remove_multiple_links(self):
        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, reverse("booking_list"))
        booking = Booking.objects.get(custom_name="Sommerlager")
        self.assertEqual(booking.links.count(), 2)
        links = list(booking.links.order_by("id"))
        edit_url = reverse("booking_edit", args=[booking.pk])
        update = {**self.data, "links-TOTAL_FORMS": "3", "links-INITIAL_FORMS": "2",
                  "links-0-id": str(links[0].pk), "links-0-title": "Aktualisierter Plan", "links-0-url": links[0].url,
                  "links-1-id": str(links[1].pk), "links-1-title": links[1].title, "links-1-url": links[1].url,
                  "links-2-title": "Allergien", "links-2-url": "https://cloud.example/allergies"}
        update_response = self.client.post(edit_url, update)
        self.assertEqual(update_response.status_code, 302)
        self.assertEqual(BookingLink.objects.filter(booking=booking).count(), 3)
        links = list(BookingLink.objects.filter(booking=booking).order_by("id"))
        self.assertEqual([link.title for link in links], ["Aktualisierter Plan", "Programm", "Allergien"])
        remove = {**self.data, "links-TOTAL_FORMS": "3", "links-INITIAL_FORMS": "3",
                  "links-0-id": str(links[0].pk), "links-0-title": links[0].title, "links-0-url": links[0].url,
                  "links-1-id": str(links[1].pk), "links-1-title": links[1].title, "links-1-url": links[1].url,
                  "links-2-id": str(links[2].pk), "links-2-title": links[2].title, "links-2-url": links[2].url,
                  "links-0-DELETE": "on", "links-1-DELETE": "on", "links-2-DELETE": "on"}
        self.client.post(edit_url, remove)
        self.assertEqual(BookingLink.objects.filter(booking=booking).count(), 0)

    def test_edit_can_add_a_link_after_all_links_were_removed(self):
        booking = Booking.objects.create(custom_name="Freizeit", start_date="2026-07-01", end_date="2026-07-04", guest_count=20)
        self.client.post(reverse("booking_edit", args=[booking.pk]), {
            "custom_name": "Freizeit", "start_date": "2026-07-01", "end_date": "2026-07-04", "guest_count": "20",
            "links-TOTAL_FORMS": "1", "links-INITIAL_FORMS": "0", "links-MIN_NUM_FORMS": "0", "links-MAX_NUM_FORMS": "100",
            "links-0-title": "Plan", "links-0-url": "https://cloud.example/plan",
        })
        self.assertEqual(list(booking.links.values_list("title", flat=True)), ["Plan"])

    def test_rejects_non_http_url(self):
        response = self.client.post(self.url, {**self.data, "links-0-url": "javascript:alert(1)"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Booking.objects.exists())
        self.assertFalse(BookingLink.objects.exists())
        self.assertContains(response, "http:// oder https://", status_code=200)

    def test_booking_drawer_partial_and_successful_redirect(self):
        drawer = self.client.get(self.url, {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "bookings/_booking_form_drawer.html")
        self.assertContains(drawer, 'data-drawer-form')

        response = self.client.post(
            f"{self.url}?drawer=1&next=%2Fverwaltung%2Fbuchungen%2F",
            self.data,
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], reverse("booking_list"))
        self.assertTrue(Booking.objects.filter(custom_name="Sommerlager").exists())

    def test_booking_edit_error_banner_only_appears_after_invalid_post(self):
        booking = Booking.objects.create(
            custom_name="Editierbare Freizeit", start_date=date(2026, 8, 3),
            end_date=date(2026, 8, 8), guest_count=47,
        )
        edit_url = reverse("booking_edit", args=[booking.pk])

        full_page = self.client.get(edit_url)
        self.assertEqual(full_page.status_code, 200)
        self.assertNotContains(full_page, "Bitte prüfe die markierten Felder.")

        drawer = self.client.get(f"{edit_url}?drawer=1", HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertNotContains(drawer, "Bitte prüfe die markierten Felder.")
        self.assertNotContains(drawer, "Buchung bearbeiten</h1>")

        invalid_data = {**self.data, "start_date": ""}
        invalid_full_page = self.client.post(edit_url, invalid_data)
        self.assertEqual(invalid_full_page.status_code, 200)
        self.assertContains(invalid_full_page, "Bitte prüfe die markierten Felder.")

        invalid_drawer = self.client.post(
            f"{edit_url}?drawer=1", invalid_data, HTTP_HX_REQUEST="true",
        )
        self.assertEqual(invalid_drawer.status_code, 200)
        self.assertContains(invalid_drawer, "Bitte prüfe die markierten Felder.")


class BookingMonthImportTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("month-import@test.local", "password", is_staff=True)
        self.client.force_login(self.staff)
        self.url = reverse("booking_month_import")
        self.data = [
            {"group_name": "Jugendkreis", "start_date": "2026-07-01", "end_date": "2026-07-04", "guest_count": 32, "arrival_meal": "FR", "departure_meal": None, "info_text": "", "use_historical_recommendation": False},
            {"group_name": "Neue Freizeit", "custom_name": "Sommerlager", "start_date": "2026-07-04", "end_date": "2026-07-08", "guest_count": 50, "arrival_meal": None, "departure_meal": "AE", "info_text": "Zeltgruppe", "use_historical_recommendation": True},
        ]

    def test_staff_imports_markdown_batch_and_matches_alias(self):
        group = GroupProfile.objects.create(name="CVJM Stuttgart", aliases=["Jugendkreis"])
        preview = self.client.post(self.url, {"action": "preview", "json_text": "Hier ist das Ergebnis:\\n```json\\n" + json.dumps(self.data) + "\\n```"})
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Bestehende Gruppe")
        self.assertContains(preview, "Neue Gruppe wird angelegt")
        response = self.client.post(self.url, {"action": "import", "selected": ["0", "1"]})
        self.assertRedirects(response, reverse("booking_list"))
        self.assertEqual(Booking.objects.count(), 2)
        imported = Booking.objects.get(group_profile=group)
        self.assertEqual(imported.custom_name, group.name)
        imported.refresh_from_db()
        self.assertFalse(imported.use_historical_recommendation)
        self.assertTrue(GroupProfile.objects.filter(name="Neue Freizeit").exists())
        other = Booking.objects.get(group_profile__name="Neue Freizeit")
        other.refresh_from_db()
        self.assertTrue(other.use_historical_recommendation)

    def test_preview_checkbox_value_is_saved_for_selected_booking(self):
        data = [{**self.data[1], "use_historical_recommendation": True}]
        preview = self.client.post(self.url, {"action": "preview", "json_text": json.dumps(data)})
        self.assertContains(preview, 'name="use_historical_recommendation" value="0"')
        response = self.client.post(self.url, {"action": "import", "selected": ["0"], "history_flags_present": "1"})
        self.assertRedirects(response, reverse("booking_list"))
        self.assertFalse(Booking.objects.get().use_historical_recommendation)

    def test_duplicate_is_unchecked_and_bad_json_is_reported(self):
        Booking.objects.create(custom_name="CVJM", start_date="2026-07-01", end_date="2026-07-04", guest_count=10)
        duplicate_data = [{**self.data[0], "group_name": "CVJM"}]
        preview = self.client.post(self.url, {"action": "preview", "json_text": json.dumps(duplicate_data)})
        self.assertContains(preview, "Mögl. Duplikat")
        self.assertNotContains(preview, 'value="0" aria-label="CVJM importieren" checked')
        invalid = self.client.post(self.url, {"action": "preview", "json_text": "[kaputt]"})
        self.assertContains(invalid, "JSON konnte nicht geprüft werden")

    def test_prompt_has_real_group_line_breaks_meal_help_and_json_example(self):
        GroupProfile.objects.create(name="Prompt-Gruppe", aliases=["Alias"])
        response = self.client.get(self.url)
        prompt = response.context["prompt"]
        self.assertIn("- Prompt-Gruppe: Alias", prompt)
        self.assertNotIn(r"\\n- Prompt-Gruppe", prompt)
        self.assertIn('"FR"=Frühstück', prompt)
        self.assertIn('"FS"=Später Nachmittag', prompt)
        self.assertIn("use_historical_recommendation (optional Boolean, Standard true", prompt)
        self.assertIn("aktuelle/naheliegende Jahr", prompt)
        self.assertIn('"arrival_meal":null', prompt)

    def test_non_staff_cannot_open_import(self):
        user = CustomUser.objects.create_user("regular-import@test.local", "password")
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 302)


class OverlappingBookingDemandRegressionTests(TestCase):
    def test_meal_fallback_survives_recommendation_rejection(self):
        group = GroupProfile.objects.create(name="Große Abweichung")
        PastStay.objects.create(group=group, year=2025, guest_count=100, k_count=2, s_count=2, departure_meal="FR")
        booking = Booking.objects.create(
            group_profile=group, custom_name=group.name, start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 3), guest_count=180,
        )
        self.assertIsNone(group.get_recommendation_for_guests(180))
        demands, _ = ermittle_tages_bedarfe([date(2026, 11, 3)], [booking])
        self.assertEqual(demands["2026-11-03"]["S_halb"], 1)

    def test_historical_meals_drive_fr_departure_demand_without_booking_meal(self):
        group = GroupProfile.objects.create(name="Frühstückshistorie")
        PastStay.objects.create(group=group, year=2025, guest_count=180, k_count=4, s_count=2, departure_meal="FR")
        day = date(2026, 11, 21)
        booking = Booking.objects.create(
            group_profile=group, custom_name=group.name, start_date=day - timedelta(days=2),
            end_date=day, guest_count=180,
        )

        demands, _ = ermittle_tages_bedarfe([day], [booking])
        need = demands[day.isoformat()]

        self.assertEqual(need["FD_abreise"], 2)
        self.assertEqual(need["S_halb"], 1)
        self.assertNotIn("S", need)
        self.assertNotIn("K", need)
        self.assertNotIn("KL/-", need)
        self.assertEqual(need["K_intern"], 1)

    def test_ae_departure_defers_cleaning_to_next_day_even_with_new_arrivals(self):
        day1 = date(2026, 11, 20)
        day2 = day1 + timedelta(days=1)
        Booking.objects.create(
            custom_name="Abreise nach Abendessen", start_date=day1 - timedelta(days=2),
            end_date=day1, guest_count=120, departure_meal="AE",
        )
        Booking.objects.create(
            custom_name="Anreise zum Abendessen", start_date=day2, end_date=day2 + timedelta(days=2),
            guest_count=100, arrival_meal="AE",
        )

        demands, _ = ermittle_tages_bedarfe([day1, day2], list(Booking.objects.all()))

        self.assertNotIn("HL", demands[day1.isoformat()])
        self.assertNotIn("H", demands[day1.isoformat()])
        self.assertEqual(demands[day1.isoformat()]["Hausrunde"], 1)
        self.assertEqual(demands[day2.isoformat()]["HL"], 1)
        self.assertGreater(demands[day2.isoformat()]["H"], 0)

    def test_ae_departure_keeps_full_day_staffing_and_departure_breakfast(self):
        day = date(2026, 11, 21)
        booking = Booking.objects.create(
            custom_name="Abendessen-Abreise", start_date=day - timedelta(days=1),
            end_date=day, guest_count=180, departure_meal="AE",
        )
        demands, _ = ermittle_tages_bedarfe([day], [booking])
        need = demands[day.isoformat()]

        self.assertEqual(need["FD_abreise"], 2)
        self.assertEqual(need["KL"], 1)
        self.assertEqual(need["K"], 4)
        self.assertEqual(need["S"], 2)
        self.assertNotIn("KL/-", need)

    def test_evening_arrival_uses_evening_only_dishwasher(self):
        day = date(2026, 11, 21)
        booking = Booking.objects.create(
            custom_name="Abendgäste", start_date=day, end_date=day + timedelta(days=1),
            guest_count=180, arrival_meal="AE",
        )

        demands, info = ermittle_tages_bedarfe([day], [booking])
        need = demands[day.isoformat()]

        self.assertEqual(need["M"], 1)
        self.assertEqual(need["FD_anreise"], 2)
        self.assertEqual(need["S_abend"], 2)
        self.assertNotIn("S", need)
        self.assertTrue(info[day.isoformat()]["s_abend_only"])

    def test_me_departure_needs_k_and_dishwasher_only_in_morning(self):
        day = date(2026, 11, 21)
        booking = Booking.objects.create(
            custom_name="Mittagsabreise", start_date=day - timedelta(days=1),
            end_date=day, guest_count=180, departure_meal="ME",
        )

        demands, info = ermittle_tages_bedarfe([day], [booking])
        need = demands[day.isoformat()]

        self.assertEqual(need["KL/-"], 1)
        self.assertEqual(need["K"], 4)
        self.assertEqual(need["S_halb"], 1)
        self.assertNotIn("S", need)
        self.assertTrue(info[day.isoformat()]["k_vormittag_only"])



    def test_small_historical_group_does_not_undercount_overlapping_guests(self):
        small_group = GroupProfile.objects.create(name="Kleine Historie")
        PastStay.objects.create(group=small_group, year=2024, guest_count=30, k_count=1, s_count=1)
        day = date(2026, 11, 21)
        Booking.objects.create(
            group_profile=small_group, custom_name="Abreisegruppe", start_date=day,
            end_date=day, guest_count=30,
        )
        Booking.objects.create(
            custom_name="Anreisegruppe", start_date=day, end_date=day,
            guest_count=180,
        )

        demands, _ = ermittle_tages_bedarfe([day], list(Booking.objects.all()))

        self.assertEqual(demands[day.isoformat()]["K"], 4)


class BookingWorkHoursTests(TestCase):
    def setUp(self):
        from apps.users.models import EmployeeProfile
        self.user = CustomUser.objects.create_user("hours@test.local", "password")
        self.employee = EmployeeProfile.objects.create(user=self.user, short_name="Worker")
        self.day = date(2026, 11, 10)
        self.roster = MonthlyRoster.objects.create(year=2026, month=11, status="READY")
        self.booking = Booking.objects.create(custom_name="Gruppe", start_date=self.day, end_date=self.day, guest_count=20)
        start = timezone.make_aware(datetime.combine(self.day, time(8)))
        self.entry = TimeEntry.objects.create(employee=self.employee, clock_in=start, clock_out=start + timedelta(hours=8))

    def assign(self, first, second="-"):
        DailyShiftAssignment.objects.update_or_create(
            roster=self.roster, employee=self.employee, date=self.day,
            defaults={"slot1": first, "slot2": second},
        )

    def test_guest_percent_for_double_half_internal_and_halfday_slots(self):
        from apps.bookings.services import booking_work_hours
        for slots, expected in [
            (('K', 'H'), 8), (('H', 'P'), 4), (('P', '-'), 0),
            (('K', '-'), 8), (('A', 'P'), 0), (('A', '-'), 0),
        ]:
            self.assign(*slots)
            self.assertEqual(booking_work_hours(self.booking)["total"], expected)

    def test_parallel_bookings_split_hours_by_guest_count(self):
        from apps.bookings.services import booking_work_hours
        self.assign("K", "H")
        other = Booking.objects.create(custom_name="Andere", start_date=self.day, end_date=self.day, guest_count=10)
        self.assertEqual(booking_work_hours(self.booking)["total"], 5.33)
        self.assertEqual(booking_work_hours(other)["total"], 2.67)


class BookingHistoryReviewTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("history-staff@test.local", "password", is_staff=True)
        from apps.users.models import EmployeeProfile
        self.employee = EmployeeProfile.objects.create(user=self.staff, short_name="Leitung")
        self.day = timezone.localdate() - timedelta(days=3)
        self.booking = Booking.objects.create(
            custom_name="Neue Freizeit", start_date=self.day, end_date=self.day,
            guest_count=42, arrival_meal="ME", departure_meal="AE",
        )
        from apps.users.models import EmployeeProfile
        self.second_employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("history-second@test.local", "password"), short_name="Alex"
        )
        roster = MonthlyRoster.objects.create(year=self.day.year, month=self.day.month, status="READY")
        DailyShiftAssignment.objects.create(roster=roster, employee=self.employee, date=self.day, slot1="K", slot2="H")
        DailyShiftAssignment.objects.create(roster=roster, employee=self.second_employee, date=self.day, slot1="H", slot2="S")
        start = timezone.make_aware(datetime.combine(self.day, time(8)))
        TimeEntry.objects.create(employee=self.employee, clock_in=start, clock_out=start + timedelta(hours=6.5))

    def test_review_prefills_actual_staffing_and_creates_group_history(self):
        self.client.force_login(self.staff)
        url = reverse("booking_history_review", args=[self.booking.pk])
        response = self.client.get(url)
        self.assertContains(response, 'value="1"')
        self.assertContains(response, "Gäste-Arbeitszeit: 6.5 h")
        response = self.client.post(url, {
            "group_name": "Neue Freizeit", "year": self.day.year, "guest_count": 42,
            "k_count": 2, "s_count": 1, "h_count": 2, "arrival_meal": "ME", "departure_meal": "AE",
            "stay_notes": "War gut besetzt.",
        })
        self.assertRedirects(response, reverse("booking_list"))
        stay = PastStay.objects.get(group__name="Neue Freizeit")
        self.assertEqual((stay.k_count, stay.s_count, stay.h_count, stay.stay_notes), (2, 1, 2, "War gut besetzt."))
        self.booking.refresh_from_db()
        self.assertTrue(self.booking.is_reviewed_to_history)
        self.assertEqual(self.booking.group_profile, stay.group)

    def test_disabled_historical_recommendation_uses_standard_staffing_and_meals(self):
        from apps.common.services.solver_demand import berechne_hausputz, berechne_kuechenhelfer
        group = GroupProfile.objects.create(name="Standardgruppe")
        PastStay.objects.create(group=group, year=2025, guest_count=42, k_count=4, s_count=5, h_count=5, arrival_meal="FR")
        booking = Booking.objects.create(
            group_profile=group, custom_name=group.name, start_date=self.day,
            end_date=self.day, guest_count=42, use_historical_recommendation=False,
        )
        demands, _ = ermittle_tages_bedarfe([self.day], [booking])
        need = demands[self.day.isoformat()]
        self.assertEqual(need["K"], berechne_kuechenhelfer(42))
        self.assertEqual(need["S"], 1)
        self.assertEqual(need["H"], berechne_hausputz(42))
        self.assertNotIn("FD_anreise", need)

    def test_historical_h_recommendation_sets_departure_and_next_day_floor(self):
        from apps.common.services.solver_demand import berechne_hausputz
        group = GroupProfile.objects.create(name="Einzelzimmer")
        PastStay.objects.create(group=group, year=2025, guest_count=42, k_count=1, s_count=1, h_count=5)
        booking = Booking.objects.create(
            group_profile=group, custom_name=group.name, start_date=self.day, end_date=self.day,
            guest_count=42, departure_meal="AE",
        )
        departure, _ = ermittle_tages_bedarfe([self.day], [booking])
        after, _ = ermittle_tages_bedarfe([self.day + timedelta(days=1)], [booking])
        self.assertEqual(departure[self.day.isoformat()]["H"], 5)
        self.assertEqual(after[(self.day + timedelta(days=1)).isoformat()]["H"], max(5, berechne_hausputz(42)))


class QuickBookingEndpointTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("booking-staff@test.local", "password", is_staff=True)
        self.member = CustomUser.objects.create_user("booking-member@test.local", "password")
        self.url = reverse("booking_quick_create")
        self.payload = {
            "start_date": "2026-11-03", "end_date": "2026-11-06", "guest_count": 24,
            "group_name": "Neue Testgruppe", "arrival_meal": "ME", "departure_meal": "AE",
            "info_text": "Zimmerrunde",
        }

    def test_staff_can_create_booking_and_group_on_the_fly(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url, data=json.dumps(self.payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        group = GroupProfile.objects.get(name="Neue Testgruppe")
        booking = Booking.objects.get(pk=response.json()["booking_id"])
        self.assertEqual(booking.group_profile, group)
        self.assertEqual(booking.custom_name, group.name)
        self.assertEqual((booking.start_date.isoformat(), booking.end_date.isoformat()), ("2026-11-03", "2026-11-06"))
        self.assertEqual(booking.guest_count, 24)
        self.assertTrue(booking.use_historical_recommendation)
        self.assertEqual((booking.arrival_meal, booking.departure_meal, booking.info_text), ("ME", "AE", "Zimmerrunde"))

    def test_quick_booking_saves_disabled_historical_recommendation(self):
        self.client.force_login(self.staff)
        payload = {**self.payload, "use_historical_recommendation": False}
        response = self.client.post(self.url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        booking = Booking.objects.get(pk=response.json()["booking_id"])
        self.assertFalse(booking.use_historical_recommendation)

    def test_non_staff_cannot_create_quick_booking(self):
        self.client.force_login(self.member)
        response = self.client.post(self.url, data=json.dumps(self.payload), content_type="application/json")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Booking.objects.exists())
        self.assertFalse(GroupProfile.objects.exists())

    def test_invalid_date_range_is_rejected(self):
        self.client.force_login(self.staff)
        payload = {**self.payload, "end_date": "2026-11-02"}
        response = self.client.post(self.url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Booking.objects.exists())


class BookingListFilterTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("filter-staff@test.local", "password", is_staff=True)
        today = timezone.localdate()
        self.past = Booking.objects.create(
            custom_name="Vergangene Gruppe", start_date=today - timedelta(days=5), end_date=today - timedelta(days=2), guest_count=20,
        )
        self.future = Booking.objects.create(
            custom_name="Kommende Gruppe", start_date=today + timedelta(days=5), end_date=today + timedelta(days=8), guest_count=30,
        )

    def test_booking_list_filters_by_mode_month_and_year(self):
        self.client.force_login(self.staff)
        default_res = self.client.get(reverse("booking_list"))
        self.assertContains(default_res, self.future.custom_name)
        self.assertNotContains(default_res, self.past.custom_name)
        self.assertNotContains(default_res, "Zurücksetzen")

        past_res = self.client.get(reverse("booking_list"), {
            "mode": "past", "month": str(self.past.start_date.month), "year": str(self.past.start_date.year),
        })
        self.assertContains(past_res, self.past.custom_name)
        self.assertNotContains(past_res, self.future.custom_name)
        self.assertContains(past_res, "Filter aktiv")
        self.assertContains(past_res, "Zurücksetzen")

    def test_booking_sorting_and_filter_retention(self):
        self.client.force_login(self.staff)
        today = timezone.localdate()
        first = Booking.objects.create(custom_name="Erste", start_date=today + timedelta(days=20), end_date=today + timedelta(days=21), guest_count=5)
        second = Booking.objects.create(custom_name="Zweite", start_date=today + timedelta(days=30), end_date=today + timedelta(days=31), guest_count=20)
        default = self.client.get(reverse("booking_list"), {"mode": "all"})
        default_ids = [x.pk for x in default.context["bookings"]]
        self.assertLess(default_ids.index(first.pk), default_ids.index(second.pk))
        sorted_response = self.client.get(reverse("booking_list"), {"mode": "all", "sort": "guests", "dir": "desc"})
        sorted_ids = [x.pk for x in sorted_response.context["bookings"]]
        self.assertLess(sorted_ids.index(second.pk), sorted_ids.index(first.pk))
        self.assertContains(sorted_response, "mode=all")
        past = self.client.get(reverse("booking_list"), {"mode": "past"})
        self.assertEqual(past.context["sort_dir"], "desc")

    def test_group_list_filters_by_name_and_alias(self):
        GroupProfile.objects.create(name="CVJM Stuttgart", aliases=["Jugendkreis", "Stuggi"])
        GroupProfile.objects.create(name="Reha-Team", aliases=["Physio"])
        self.client.force_login(self.staff)

        res_alias = self.client.get(reverse("group_list"), {"q": "stuggi"})
        self.assertContains(res_alias, "CVJM Stuttgart")
        self.assertNotContains(res_alias, "Reha-Team")
        self.assertContains(res_alias, 'id="group-results"')
        self.assertContains(res_alias, 'id="group-filter-reset" hx-disinherit="*"')
        self.assertContains(res_alias, 'href="/verwaltung/buchungen/gruppen/" hx-boost="true"')
        self.assertContains(res_alias, "Zurücksetzen")
