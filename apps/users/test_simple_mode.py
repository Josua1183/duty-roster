from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.timekeeping.models import TimeBreak, TimeEntry
from apps.users.forms import EmployeeForm
from apps.users.models import CustomUser, EmployeeProfile


class SimpleModeTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("simple-staff@test.local", "password", is_staff=True)
        self.staff_profile = EmployeeProfile.objects.create(user=self.staff, short_name="Leitung")
        self.worker = CustomUser.objects.create_user("simple-worker@test.local", "password")
        self.profile = EmployeeProfile.objects.create(
            user=self.worker, short_name="Alex", simple_mode=True,
        )

    def test_employee_form_exposes_simple_mode_as_a_checkbox(self):
        form = EmployeeForm(instance=self.profile, user_instance=self.profile.user)
        self.assertEqual(form.fields["simple_mode"].widget.input_type, "checkbox")

        self.client.force_login(self.staff)
        edit_url = reverse("employee_edit", args=[self.profile.pk])
        response = self.client.get(edit_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Einfacher Modus – schlichte Handy-Ansicht")
        self.assertContains(response, 'id="id_simple_mode"')
        drawer_url = f"{edit_url}?drawer=1"
        drawer = self.client.get(drawer_url, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertContains(drawer, "Einfacher Modus – schlichte Handy-Ansicht")
        self.assertContains(drawer, 'id="id_simple_mode"')
        for field_name in form.fields:
            with self.subTest(field=field_name):
                self.assertContains(response, f'name="{field_name}"')
                self.assertContains(drawer, f'name="{field_name}"')

        data = {
            "email": self.profile.user.email,
            "short_name": self.profile.short_name,
            "role_type": self.profile.role_type,
            "skills": self.profile.skills,
            "allowed_weekdays": [str(day) for day in self.profile.allowed_weekdays],
            "availability_periods": "[]",
            "preferences": "{}",
            "weekly_hours_changes": "[]",
            "weekly_hours": str(self.profile.weekly_hours),
            "annual_vacation_days": str(self.profile.annual_vacation_days),
            "max_days_month": str(self.profile.max_days_month),
            "max_consecutive_days": str(self.profile.max_consecutive_days),
        }
        unchecked = self.client.post(edit_url, data)
        self.assertRedirects(unchecked, reverse("employee_list"))
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.simple_mode)

        data["simple_mode"] = "on"
        checked = self.client.post(drawer_url, data, HTTP_HX_REQUEST="true")
        self.assertEqual(checked.status_code, 204)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.simple_mode)

    def test_create_form_defaults_to_simple_mode_without_changing_bound_post_default(self):
        form = EmployeeForm(is_create=True)
        self.assertTrue(form["simple_mode"].value())

        staff_form = EmployeeForm(is_create=True, initial={"is_staff": True})
        self.assertFalse(staff_form["simple_mode"].value())

        bound_form = EmployeeForm(data={}, is_create=True)
        self.assertFalse(bound_form["simple_mode"].value())

    def test_employee_can_toggle_own_simple_mode_without_affecting_other_users(self):
        other_user = CustomUser.objects.create_user("other-simple-worker@test.local", "password")
        other_profile = EmployeeProfile.objects.create(user=other_user, short_name="Mara")
        self.client.force_login(self.worker)
        toggle_url = reverse("simple_mode_toggle")

        full_view = self.client.post(toggle_url, {"next": reverse("home")}, follow=True)

        self.profile.refresh_from_db()
        other_profile.refresh_from_db()
        self.assertFalse(self.profile.simple_mode)
        self.assertFalse(other_profile.simple_mode)
        self.assertRedirects(full_view, reverse("home"))
        self.assertContains(full_view, "Zur Vollansicht gewechselt.")

        simple_view = self.client.post(toggle_url, {"next": reverse("profile")}, follow=True)

        self.profile.refresh_from_db()
        other_profile.refresh_from_db()
        self.assertTrue(self.profile.simple_mode)
        self.assertFalse(other_profile.simple_mode)
        self.assertRedirects(simple_view, reverse("profile"))
        self.assertContains(simple_view, "Zur einfachen Handy-Ansicht gewechselt.")

    def test_simple_mode_toggle_requires_login_and_post(self):
        toggle_url = reverse("simple_mode_toggle")

        response = self.client.post(toggle_url)
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.worker)
        response = self.client.get(toggle_url)
        self.assertEqual(response.status_code, 405)

    def test_simple_home_has_large_actions_and_no_staff_sidebar(self):
        self.client.force_login(self.worker)

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-pwa-install-guide="home"')
        self.assertContains(response, 'id="toast-container"')
        self.assertContains(response, 'id="clock-card"')
        self.assertNotContains(response, "Monatsübersicht →")
        self.assertContains(response, "Arbeitszeit nachtragen")
        self.assertContains(response, "Meine nächsten Schichten")
        self.assertContains(response, "Urlaub oder Freiwunsch eintragen")
        self.assertContains(response, "Ich bin krank (Krankmelden)")
        html = response.content.decode()
        footer_position = html.index('class="mt-auto border-t border-slate-200 px-4 py-4 text-center text-xs text-slate-400"')
        self.assertLess(html.index("</main>"), footer_position)
        self.assertIn('aria-label="Hauptnavigation"', html)
        self.assertIn('class="h-5 w-5 shrink-0"', html)
        for item in ("Start", "Schichten", "Zeiten", "Urlaub / Krank"):
            with self.subTest(item=item):
                self.assertContains(response, item)
        self.assertNotContains(response, "Mein Bereich")
        self.assertNotContains(response, "Verwaltung")

    def test_profile_renders_pwa_install_guide(self):
        self.client.force_login(self.worker)

        response = self.client.get(reverse("profile"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-pwa-install-guide="profile"')
        self.assertContains(response, "App auf dem Handy installieren")

    def test_simple_time_entry_form_saves_date_times_and_optional_break(self):
        self.client.force_login(self.worker)
        form_url = reverse("time_entry_create")
        page = self.client.get(form_url)
        self.assertEqual(page.status_code, 200)
        for label in ("Datum", "Start-Uhrzeit", "End-Uhrzeit", "Pause in Minuten (optional)"):
            self.assertContains(page, label)

        entry_date = timezone.localdate() - timedelta(days=1)
        response = self.client.post(form_url, {
            "entry_date": entry_date.isoformat(), "start_time": "08:00",
            "end_time": "16:30", "break_minutes": "30",
        })

        self.assertRedirects(response, reverse("timekeeping_overview"))
        entry = TimeEntry.objects.get(employee=self.profile)
        self.assertEqual(timezone.localtime(entry.clock_in).date(), entry_date)
        self.assertEqual(timezone.localtime(entry.clock_in).strftime("%H:%M"), "08:00")
        self.assertEqual(timezone.localtime(entry.clock_out).strftime("%H:%M"), "16:30")
        self.assertEqual(TimeBreak.objects.filter(time_entry=entry).count(), 1)
        self.assertEqual(entry.break_seconds, 1800)

    def test_simple_time_entry_form_rejects_end_before_start_and_long_breaks(self):
        self.client.force_login(self.worker)
        form_url = reverse("time_entry_create")
        entry_date = timezone.localdate().isoformat()

        for values in (
            {"entry_date": entry_date, "start_time": "16:00", "end_time": "08:00", "break_minutes": "0"},
            {"entry_date": entry_date, "start_time": "08:00", "end_time": "08:30", "break_minutes": "30"},
        ):
            with self.subTest(values=values):
                response = self.client.post(form_url, values)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Bitte prüfe deine Eingaben.")
        self.assertFalse(TimeEntry.objects.filter(employee=self.profile).exists())

    def test_simple_clock_actions_and_personal_time_page_keep_htmx_target(self):
        self.client.force_login(self.worker)

        response = self.client.post(reverse("clock_in"), {}, HTTP_HX_REQUEST="true")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="clock-card"')
        overview = self.client.get(reverse("timekeeping_overview"))
        self.assertEqual(overview.status_code, 200)
        self.assertContains(overview, 'id="clock-card"')
        self.assertContains(overview, "Meine Zeiten")
        self.assertNotContains(overview, "staff-sort-table")

    def test_simple_mode_pages_show_cards_without_filters_or_wide_roster(self):
        self.client.force_login(self.worker)
        today = timezone.localdate()

        roster = self.client.get(reverse("monatsplan_ansicht", args=(today.year, today.month)))
        self.assertEqual(roster.status_code, 200)
        self.assertContains(roster, "Meine Schichten")
        self.assertNotContains(roster, 'id="roster-table"')

        wishes = self.client.get(reverse("absence_board"))
        self.assertEqual(wishes.status_code, 200)
        self.assertContains(wishes, "Deine eingetragenen Wünsche")
        self.assertContains(wishes, "Wunsch absenden")
        self.assertNotContains(wishes, 'aria-label="Filter"')

        sick_leave = self.client.get(reverse("sick_leave"))
        self.assertEqual(sick_leave.status_code, 200)
        self.assertContains(sick_leave, "Krankmeldung absenden")
        self.assertNotContains(sick_leave, 'aria-label="Filter"')

    def test_staff_profile_setting_does_not_replace_staff_navigation(self):
        self.staff_profile.simple_mode = True
        self.staff_profile.save(update_fields=["simple_mode"])
        self.client.force_login(self.staff)

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "VERWALTUNG")
        self.assertNotContains(response, "Urlaub / Krank")