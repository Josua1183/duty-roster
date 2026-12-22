import datetime
import json
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.absences.models import AbsenceRequest, OpenShiftGap
from apps.users.models import CustomUser, EmployeeProfile
from .models import DailyShiftAssignment, MonthlyRoster
from .services import get_shift_style


class RosterTests(TestCase):
    def setUp(self):
        self.admin = CustomUser.objects.create_user("admin@test.local", "password", is_staff=True)
        self.user = CustomUser.objects.create_user("worker@test.local", "password")
        self.employee = EmployeeProfile.objects.create(user=self.user, short_name="Worker", role_type="MINI")
        self.roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        self.shift = DailyShiftAssignment.objects.create(
            roster=self.roster, employee=self.employee, date=datetime.date(2026, 9, 1), slot1="FD", slot2="H"
        )

    def test_ort_is_hidden_without_work_shift_and_visible_after_assignment(self):
        from apps.roster.services import build_monthly_roster_data

        ort_user = CustomUser.objects.create_user("ort-plan@test.local", "password")
        ort = EmployeeProfile.objects.create(user=ort_user, short_name="Ortshilfe", role_type="ORT", skills=["K"])
        data = build_monthly_roster_data(2026, 9, self.roster, None, datetime.date(2026, 9, 1))
        self.assertNotIn(ort, data["employees"])
        DailyShiftAssignment.objects.create(roster=self.roster, employee=ort, date=datetime.date(2026, 9, 2), slot1="K", slot2="-")
        data = build_monthly_roster_data(2026, 9, self.roster, None, datetime.date(2026, 9, 1))
        self.assertIn(ort, data["employees"])

    def test_ort_is_excluded_from_solver_employee_input(self):
        from apps.common.services.solver_engine import _solver_employees

        ort_user = CustomUser.objects.create_user("ort-solver@test.local", "password")
        ort = EmployeeProfile.objects.create(user=ort_user, short_name="OrtSolver", role_type="ORT", skills=["K"])
        self.assertNotIn(ort, _solver_employees(EmployeeProfile.objects.filter(user__is_active=True)))

    def test_cards_view_only_loads_current_profile_shifts_and_skips_daily_needs(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        other_user = CustomUser.objects.create_user("other-worker@test.local", "password")
        other_employee = EmployeeProfile.objects.create(user=other_user, short_name="Other", role_type="MINI")
        DailyShiftAssignment.objects.create(
            roster=self.roster, employee=other_employee,
            date=datetime.date(2026, 9, 2), slot1="FD", slot2="H",
        )
        self.roster.is_published = True
        self.roster.save(update_fields=["is_published"])
        self.client.force_login(self.user)

        with patch("apps.common.services.solver_service.ermittle_tages_bedarfe", return_value=({}, {})) as daily_needs:
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]) + "?view=cards")

        self.assertEqual(response.status_code, 200)
        daily_needs.assert_not_called()
        shift_queries = [query["sql"] for query in queries if "dailyshiftassignment" in query["sql"].lower()]
        self.assertEqual(len(shift_queries), 1)
        self.assertIn('"employee_id" = {}'.format(self.employee.pk), shift_queries[0])
        self.assertEqual(response.context["employees"], [self.employee])

    def test_ferie_only_sees_published_month_with_real_shift_and_cards(self):
        ferie_user = CustomUser.objects.create_user("ferie@test.local", "password")
        ferie = EmployeeProfile.objects.create(
            user=ferie_user, short_name="Ferienhilfe", role_type="FERIE",
            availability_periods=[{"start": "2026-09-03", "end": "2026-09-03"}],
        )
        self.roster.is_published = True
        self.roster.save()
        self.client.force_login(ferie_user)
        url = reverse("monatsplan_ansicht", args=[2026, 9])
        response = self.client.get(url + "?view=table")
        self.assertFalse(response.context["is_visible"])
        self.assertContains(response, "Du bist in diesem Monat nicht im Dienstplan eingeteilt.")

        DailyShiftAssignment.objects.create(
            roster=self.roster, employee=ferie, date=datetime.date(2026, 9, 3), slot1="FD", slot2="-",
        )
        response = self.client.get(url + "?view=table")
        self.assertTrue(response.context["is_visible"])
        self.assertEqual(response.context["view_mode"], "cards")
        self.assertNotContains(response, "Große Gesamtübersicht")
        self.assertNotContains(response, "FD/H")
        self.assertEqual([day["date"] for day in response.context["my_days"]], [datetime.date(2026, 9, 3)])

    def test_month_roster_wish_table_excludes_sick_leave(self):
        vacation = AbsenceRequest.objects.create(
            employee=self.employee, absence_type="U", status="APPROVED",
            start_date=datetime.date(2026, 9, 5), end_date=datetime.date(2026, 9, 6),
        )
        sick_leave = AbsenceRequest.objects.create(
            employee=self.employee, absence_type="KR", status="APPROVED",
            start_date=datetime.date(2026, 9, 7), end_date=datetime.date(2026, 9, 8),
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))

        self.assertIn(vacation, response.context["month_absences"])
        self.assertNotIn(sick_leave, response.context["month_absences"])

    def test_uncovered_gap_cancel_is_a_targeted_post_form_on_month_plan(self):
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=datetime.date(2026, 9, 10), source_type="UNCOVERED",
            original_employee=None, missing_slot1="K",
        )
        dismiss_url = reverse("gap_dismiss", args=[gap.pk])
        month_url = reverse("monatsplan_ansicht", args=[self.roster.year, self.roster.month])
        self.client.force_login(self.admin)

        with patch("apps.roster.views.cleanup_orphaned_open_gaps"):
            response = self.client.get(month_url)

        self.assertContains(
            response,
            f'<form method="post" action="{dismiss_url}" hx-post="{dismiss_url}" hx-target="#uncovered-gap-{gap.pk}" hx-swap="delete"',
            html=False,
        )
        self.assertContains(response, f'name="next" value="{month_url}"', html=False)
        self.assertNotContains(response, f'<a href="{dismiss_url}"', html=False)

    def test_uncovered_gap_cancel_is_a_targeted_post_form_on_dashboard(self):
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=datetime.date.today() + datetime.timedelta(days=10), source_type="UNCOVERED",
            original_employee=None, missing_slot1="K",
        )
        dismiss_url = reverse("gap_dismiss", args=[gap.pk])
        self.client.force_login(self.admin)

        response = self.client.get(reverse("home"))

        self.assertContains(
            response,
            f'<form method="post" action="{dismiss_url}" hx-post="{dismiss_url}" hx-target="#uncovered-gap-{gap.pk}" hx-swap="delete"',
            html=False,
        )
        self.assertContains(response, f'name="next" value="{reverse("home")}"', html=False)
        self.assertContains(response, 'name="scope" value="dashboard"', html=False)

    def test_open_uncovered_h_is_clickable_on_month_and_refresh_and_modal_endpoint_works(self):
        with patch("apps.common.services.solver_service.ermittle_tages_bedarfe", return_value=({"2026-09-02": {"H": 1}}, {})), patch(
            "apps.roster.services.compute_uncovered_for_day", return_value=["H"]
        ):
            self.client.force_login(self.admin)
            month_url = reverse("monatsplan_ansicht", args=[2026, 9])
            response = self.client.get(month_url)
            self.assertContains(response, 'data-open-request')
            self.assertContains(response, 'data-date="2026-09-02"')
            self.assertContains(response, 'data-code="H"')
            modal_url = reverse("uncovered_request_create", args=[2026, 9])
            self.assertContains(response, f'data-uncovered-request-url="{modal_url}"')

            refreshed = self.client.get(reverse("roster_table_refresh", args=[2026, 9]), HTTP_HX_REQUEST="true")
            self.assertContains(refreshed, 'data-open-request')
            self.assertContains(refreshed, 'data-code="H"')
            self.assertContains(refreshed, f'data-uncovered-request-url="{modal_url}"')

        with patch("apps.absences.views.uncovered_candidates", return_value=[]):
            modal = self.client.get(modal_url, {"date": "2026-09-02", "code": "H"}, HTTP_HX_REQUEST="true")
        self.assertEqual(modal.status_code, 200)
        self.assertContains(modal, "H · 02.09.2026")

    def test_open_request_click_handler_is_body_script_and_allows_empty_data_attribute_under_boost(self):
        from pathlib import Path

        template = Path("templates/roster/monatsplan.html").read_text()
        handler = template.split("{% block extra_scripts %}", 1)[1].split("{% endblock %}", 1)[0]
        self.assertIn("event.target.closest('[data-open-request]')", handler)
        self.assertNotIn("event.target.closest('[hx-boost=", handler)
        self.assertNotIn("dataset.openRequest)", handler)
        self.assertIn("document.getElementById('uncovered-request-dialog')", handler)
        self.assertIn("data-open-request", template)

    def test_multi_uncovered_count_expands_into_individual_request_buttons(self):
        from apps.roster.services import build_monthly_roster_data

        with patch("apps.common.services.solver_service.ermittle_tages_bedarfe", return_value=({"2026-09-02": {"H": 2}}, {})), patch(
            "apps.roster.services.compute_uncovered_for_day", return_value=["2xH"]
        ):
            self.client.force_login(self.admin)
            response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertEqual(response.content.count(b'data-code="H"'), 2)

    def test_roster_table_refresh_requires_staff(self):
        url = reverse("roster_table_refresh", args=[2026, 9])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="roster-table"')

    def test_color_priority_and_code(self):
        self.assertIn("pink", get_shift_style("FD", True))
        self.assertEqual(self.shift.display_code, "FD/H")
        self.assertEqual(DailyShiftAssignment(slot1="KR", slot2="-").display_code, "kr")
        self.assertIn("text-red", get_shift_style("KR"))

    def test_unpublished_plan_hidden_from_employee(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertContains(response, "noch nicht veröffentlicht")
        self.assertNotContains(response, "FD/H")

    def test_month_view_and_published_cards(self):
        self.roster.is_published = True
        self.roster.save()
        self.client.force_login(self.user)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Große Gesamtübersicht")

    def test_ready_roster_displays_free_as_f_and_uses_free_style(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertContains(response, 'data-booking-start="2026-09-02"')
        self.assertEqual(response.content.count(b'data-booking-start="2026-09-02"'), 4)
        day_row = next(row for row in response.context["days_rows"] if row["date"] == datetime.date(2026, 9, 2))
        free_cell = next(cell for cell in day_row["cells"] if cell["employee_id"] == self.employee.id)
        self.assertEqual(free_cell["display_code"], "F")
        self.assertIn("bg-gray-50", free_cell["style_classes"])

    def test_approved_free_wish_is_red_in_table_and_cards(self):
        AbsenceRequest.objects.create(
            employee=self.employee,
            absence_type="F",
            status="APPROVED",
            start_date=datetime.date(2026, 9, 2),
            end_date=datetime.date(2026, 9, 2),
        )
        self.client.force_login(self.admin)
        table_response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        day_row = next(row for row in table_response.context["days_rows"] if row["date"] == datetime.date(2026, 9, 2))
        free_cell = next(cell for cell in day_row["cells"] if cell["employee_id"] == self.employee.id)
        self.assertIn("text-red-600", free_cell["style_classes"])
        self.assertContains(table_response, 'title="Genehmigter Freiwunsch"')
        refreshed_table = self.client.get(
            reverse("roster_table_refresh", args=[2026, 9]), HTTP_HX_REQUEST="true",
        )
        self.assertContains(refreshed_table, 'title="Genehmigter Freiwunsch"')

        self.roster.is_published = True
        self.roster.save()
        self.client.force_login(self.user)
        cards_response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        free_day = next(day for day in cards_response.context["my_days"] if day["date"] == datetime.date(2026, 9, 2))
        self.assertEqual(free_day["display_code"], "F")
        self.assertIn("text-red-600", free_day["style_classes"])
        self.assertContains(cards_response, 'title="Genehmigter Freiwunsch"')

    def test_approved_free_wish_is_red_in_shift_api_responses(self):
        AbsenceRequest.objects.create(
            employee=self.employee,
            absence_type="F",
            status="APPROVED",
            start_date=datetime.date(2026, 9, 1),
            end_date=datetime.date(2026, 9, 3),
        )
        self.client.force_login(self.admin)
        save_response = self.client.post(
            reverse("save_shift_api", args=[2026, 9]),
            data=json.dumps({"date": "2026-09-01", "employee_id": self.employee.id, "slot1": "F", "slot2": "-"}),
            content_type="application/json",
        )
        self.assertEqual(save_response.status_code, 200)
        self.assertIn("text-red-600", save_response.json()["style_classes"])
        self.assertTrue(save_response.json()["is_approved_free_wish"])

        bulk_response = self.client.post(
            reverse("bulk_save_shifts_api", args=[2026, 9]),
            data=json.dumps({"shifts": [{"date": "2026-09-02", "employee_id": self.employee.id}], "slot1": "F"}),
            content_type="application/json",
        )
        self.assertEqual(bulk_response.status_code, 200)
        bulk_shift = bulk_response.json()["shifts"][0]
        self.assertIn("text-red-600", bulk_shift["style_classes"])
        self.assertTrue(bulk_shift["is_approved_free_wish"])

        other_user = CustomUser.objects.create_user("other-worker@test.local", "password")
        other_employee = EmployeeProfile.objects.create(user=other_user, short_name="Other", role_type="MINI")
        DailyShiftAssignment.objects.create(
            roster=self.roster, employee=self.employee, date=datetime.date(2026, 9, 3), slot1="FD", slot2="H",
        )
        DailyShiftAssignment.objects.create(
            roster=self.roster, employee=other_employee, date=datetime.date(2026, 9, 3), slot1="F", slot2="-",
        )
        swap_response = self.client.post(
            reverse("swap_shift_api", args=[2026, 9]),
            data=json.dumps({
                "date": "2026-09-03",
                "source_employee_id": self.employee.id,
                "target_employee_id": other_employee.id,
            }),
            content_type="application/json",
        )
        self.assertEqual(swap_response.status_code, 200)
        self.assertIn("text-red-600", swap_response.json()["source"]["style_classes"])
        self.assertTrue(swap_response.json()["source"]["is_approved_free_wish"])

    def test_leitung_without_assignment_is_displayed_as_dash(self):
        leitung_user = CustomUser.objects.create_user("leitung-leitung@test.local", "password")
        leitung = EmployeeProfile.objects.create(user=leitung_user, short_name="Leitung", role_type="LEITUNG")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        day_row = next(row for row in response.context["days_rows"] if row["date"] == datetime.date(2026, 9, 2))
        cell = next(cell for cell in day_row["cells"] if cell["employee_id"] == leitung.id)
        self.assertEqual(cell["display_code"], "-")

    def test_approved_absence_without_assignment_is_shown_in_cards(self):
        from apps.absences.models import AbsenceRequest
        AbsenceRequest.objects.create(
            employee=self.employee,
            absence_type="U",
            start_date=datetime.date(2026, 9, 2),
            end_date=datetime.date(2026, 9, 2),
            status="APPROVED",
        )
        self.roster.is_published = True
        self.roster.save()
        self.client.force_login(self.user)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        absence_day = next(day for day in response.context["my_days"] if day["date"] == datetime.date(2026, 9, 2))
        self.assertEqual(absence_day["display_code"], "U")
        self.assertIn("text-red", absence_day["style_classes"])
        self.assertEqual(absence_day["headline"], "Urlaub")

    def test_actions_are_post_only(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("trigger_solver", args=[2026, 9])).status_code, 405)
        self.assertEqual(self.client.get(reverse("toggle_publish", args=[2026, 9])).status_code, 405)

    def test_publish_toggle(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("toggle_publish", args=[2026, 9]))
        self.roster.refresh_from_db()
        self.assertTrue(self.roster.is_published)

    def test_manual_dash_is_preserved_as_not_employed_code(self):
        self.client.force_login(self.admin)
        payload = {"employee_id": self.employee.id, "date": "2026-09-01", "slot1": "-", "slot2": "-", "has_m": False}
        response = self.client.post(reverse("save_shift_api", args=[2026, 9]), data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.slot1, "-")
        self.assertEqual(self.shift.display_code, "-")
        self.assertTrue(self.shift.is_manually_edited)

    def test_regeneration_preserves_manual_entries_by_default(self):
        self.client.force_login(self.admin)
        with patch("apps.roster.views.threading.Thread") as thread_class:
            self.client.post(reverse("trigger_solver", args=[2026, 9]))
        thread_class.assert_called_once_with(
            target=__import__("apps.roster.views", fromlist=["_run_solver_background"])._run_solver_background,
            args=(2026, 9, True), daemon=True,
        )
        thread_class.return_value.start.assert_called_once_with()

    def test_manual_kr_overwrite_closes_gap_and_clear_roster_closes_remaining_gaps(self):
        from apps.absences.models import OpenShiftGap
        self.client.force_login(self.admin)
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.shift.date, original_employee=self.employee, missing_slot1="FD", missing_slot2="H")
        self.shift.slot1, self.shift.slot2 = "KR", "-"
        self.shift.save()
        payload = {"employee_id": self.employee.id, "date": self.shift.date.isoformat(), "slot1": "F", "slot2": "-"}
        response = self.client.post(reverse("save_shift_api", args=[2026, 9]), data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)

        open_gap = OpenShiftGap.objects.create(roster=self.roster, date=datetime.date(2026, 9, 2), original_employee=self.employee, missing_slot1="K")
        self.client.post(reverse("clear_roster", args=[2026, 9]))
        open_gap.refresh_from_db()
        self.assertEqual(open_gap.status, OpenShiftGap.STATUS_CLOSED)

    def test_solver_cleanup_closes_gap_without_kr_after_replan(self):
        from apps.absences.models import OpenShiftGap
        from apps.absences.services import cleanup_orphaned_open_gaps
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.shift.date, original_employee=self.employee, missing_slot1="FD")
        cleanup_orphaned_open_gaps(self.roster)
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)

    def test_bulk_kr_overwrite_creates_gap_for_previous_work_shift(self):
        from apps.absences.models import OpenShiftGap
        self.client.force_login(self.admin)
        payload = {"slot1": "KR", "slot2": "-", "shifts": [{"employee_id": self.employee.id, "date": "2026-09-01"}]}
        response = self.client.post(reverse("bulk_save_shifts_api", args=[2026, 9]), data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        gap = OpenShiftGap.objects.get(roster=self.roster, original_employee=self.employee, date=self.shift.date)
        self.assertEqual((gap.missing_slot1, gap.missing_slot2), ("FD", "H"))

    def test_manual_edit_json(self):
        self.client.force_login(self.admin)
        payload = {"employee_id": self.employee.id, "date": "2026-09-01", "slot1": "KR", "slot2": "-", "has_m": False}
        response = self.client.post(reverse("save_shift_api", args=[2026, 9]), data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.shift.refresh_from_db()
        self.assertTrue(self.shift.is_manually_edited)
        self.assertEqual(response.json()["display_code"], "kr")

    @patch("apps.roster.views.threading.Thread.start")
    def test_generate_is_post_and_sets_calculating(self, _start):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("trigger_solver", args=[2026, 10]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(MonthlyRoster.objects.filter(year=2026, month=10, status="CALCULATING").exists())

    def test_settings_and_template(self):
        from django.conf import settings
        from django.template.loader import get_template
        self.assertEqual(settings.TIME_ZONE, "Europe/Berlin")
        self.assertEqual(settings.LANGUAGE_CODE, "de-de")
        get_template("roster/monatsplan.html")
        get_template("roster/_shift_legend_and_modals.html")

    def test_active_roles_render_including_mini_and_chef(self):
        chef_user = CustomUser.objects.create_user("chef@test.local", "password")
        EmployeeProfile.objects.create(user=chef_user, short_name="Chef", role_type="CHEF")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        roles = [employee.role_type for employee in response.context["employees"]]
        self.assertIn("CHEF", roles)
        self.assertIn("MINI", roles)

    @patch("apps.roster.views.threading.Thread.start")
    def test_solver_fixed_free_day_bonus_does_not_force_unsatisfiable_model(self, _start):
        from ortools.sat.python import cp_model

        class FakeSolver:
            def __init__(self):
                self.parameters = type("Parameters", (), {})()

            def Solve(self, model):
                return cp_model.MODEL_INVALID

        with patch("apps.common.services.solver_service.cp_model.CpSolver", FakeSolver):
            from apps.common.services.solver_service import berechne_monatsplan_in_db
            ok, message = berechne_monatsplan_in_db(2026, 9)

        self.assertFalse(ok)
        self.assertIn("Keine gültige Lösung", message)


class ExternalWorkSolverTests(TestCase):
    def test_solver_never_assigns_external_work_automatically(self):
        from apps.common.services.solver_constants import TASKS
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("external-auto@test.local", "password"),
            short_name="External",
            role_type="FEST",
            skills=["A"],
            max_days_month=31,
            max_consecutive_days=31,
        )

        def no_demand(dates, _bookings):
            return ({day.isoformat(): {} for day in dates}, {day.isoformat(): {} for day in dates})

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", no_demand):
            ok, message = berechne_monatsplan_in_db(2026, 9, preserve_manual=False)

        self.assertIn("A", TASKS)
        self.assertTrue(ok, message)
        assignments = DailyShiftAssignment.objects.filter(roster__year=2026, roster__month=9, employee=employee)
        self.assertTrue(assignments.exists())
        self.assertFalse(any("A" in (assignment.slot1, assignment.slot2) for assignment in assignments))

    def test_manual_a_p_counts_as_work_across_previous_month_for_five_day_rule(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("external-manual@test.local", "password"),
            short_name="External manual",
            role_type="MINI",
            skills=["K"],
            max_days_month=31,
            max_consecutive_days=5,
        )
        previous_roster = MonthlyRoster.objects.create(year=2026, month=7, status="READY")
        current_roster = MonthlyRoster.objects.create(year=2026, month=8, status="READY")
        for day in range(28, 32):
            DailyShiftAssignment.objects.create(
                roster=previous_roster,
                employee=employee,
                date=datetime.date(2026, 7, day),
                slot1="A",
                slot2="-",
                is_manually_edited=True,
            )
        current_day = datetime.date(2026, 8, 1)
        next_day = current_day + datetime.timedelta(days=1)
        DailyShiftAssignment.objects.create(
            roster=current_roster,
            employee=employee,
            date=current_day,
            slot1="A",
            slot2="P",
            is_manually_edited=True,
        )

        def demand(dates, _bookings):
            return (
                {day.isoformat(): ({"K": 1} if day == next_day else {}) for day in dates},
                {day.isoformat(): {} for day in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 8, preserve_manual=True)

        self.assertTrue(ok, message)
        current_assignment = DailyShiftAssignment.objects.get(roster=current_roster, employee=employee, date=current_day)
        next_assignment = DailyShiftAssignment.objects.get(roster=current_roster, employee=employee, date=next_day)
        self.assertEqual((current_assignment.slot1, current_assignment.slot2), ("A", "P"))
        self.assertIn(next_assignment.slot1, ("F", "-"))

    def test_manual_external_work_does_not_cover_kitchen_demand(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        external = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("external-demand@test.local", "password"),
            short_name="External demand",
            role_type="MINI",
            max_days_month=31,
        )
        kitchen = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("kitchen-demand@test.local", "password"),
            short_name="Kitchen demand",
            role_type="MINI",
            skills=["K"],
            max_days_month=31,
        )
        day = datetime.date(2026, 9, 10)
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        DailyShiftAssignment.objects.create(
            roster=roster, employee=external, date=day, slot1="A", slot2="A", is_manually_edited=True,
        )

        def demand(dates, _bookings):
            return (
                {current.isoformat(): ({"K": 1} if current == day else {}) for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 9, preserve_manual=True)

        self.assertTrue(ok, message)
        kitchen_assignment = DailyShiftAssignment.objects.get(roster=roster, employee=kitchen, date=day)
        self.assertEqual(kitchen_assignment.slot1, "K")
        self.assertEqual(
            (DailyShiftAssignment.objects.get(roster=roster, employee=external, date=day).slot1,
             DailyShiftAssignment.objects.get(roster=roster, employee=external, date=day).slot2),
            ("A", "A"),
        )


class ExternalWorkDisplayTests(TestCase):
    def test_external_work_is_available_and_described_for_mobile(self):
        from apps.roster.services import (
            SLOT1_CHOICES, SLOT2_CHOICES, VALID_SLOT_CODES, describe_shift_for_employee, get_shift_style,
        )

        self.assertIn("A", VALID_SLOT_CODES)
        self.assertIn(("A", "A – Auswärts arbeiten"), SLOT1_CHOICES)
        self.assertIn(("A", "A – Auswärts arbeiten"), SLOT2_CHOICES)
        self.assertEqual(get_shift_style("A"), "bg-orange-500 text-white font-semibold")
        self.assertEqual(describe_shift_for_employee("A", "A", False)["headline"], "Auswärts arbeiten")


class YouthProtectionSolverTests(TestCase):
    def setUp(self):
        self.worker = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("minor-solver@test.local", "password"),
            short_name="Minor", role_type="PART_TIME", birth_date=datetime.date(2010, 1, 1),
            skills=["K", "FD"], max_days_month=31, max_consecutive_days=31,
        )

    def _solve_demand(self, year, month, day, demand):
        from apps.common.services.solver_service import berechne_monatsplan_in_db
        from apps.common.services.solver_engine import _easter_sunday

        def needs(dates, _bookings):
            daily = {d.isoformat(): (demand if d == day else {}) for d in dates}
            return daily, {d.isoformat(): {} for d in dates}

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", needs):
            ok, message = berechne_monatsplan_in_db(year, month, preserve_manual=True)
        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=year, month=month)
        return DailyShiftAssignment.objects.get(roster=roster, employee=self.worker, date=day)

    def test_silvester_minor_has_no_afternoon_shift_but_fd_remains_available(self):
        day = datetime.date(2026, 12, 31)
        assignment = self._solve_demand(2026, 12, day, {"K": 1})
        self.assertEqual(assignment.slot2, "-")

        other = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("other-solver@test.local", "password"),
            short_name="Other", role_type="PART_TIME", skills=["FD"],
            max_days_month=31, max_consecutive_days=31,
        )
        roster = MonthlyRoster.objects.get(year=2026, month=12)
        DailyShiftAssignment.objects.create(
            roster=roster, employee=other, date=day, slot1="FD", slot2="-", is_manually_edited=True,
        )
        assignment = self._solve_demand(2026, 12, day, {"FD_abreise": 2})
        self.assertEqual(assignment.slot1, "FD")

    def test_minor_not_assigned_on_strict_holidays(self):
        from apps.common.services.solver_engine import _easter_sunday
        for day in (datetime.date(2026, 1, 1), datetime.date(2026, 12, 25), datetime.date(2026, 5, 1), _easter_sunday(2026)):
            with self.subTest(day=day):
                assignment = self._solve_demand(day.year, day.month, day, {"FD": 1})
                self.assertIn(assignment.slot1, ("-", "F"))
                self.assertEqual(assignment.slot2, "-")


class DepartureDishwasherSolverTests(TestCase):
    def test_solver_generates_exactly_one_morning_dishwasher_for_fr_departure(self):
        from apps.bookings.models import Booking, GroupProfile, PastStay
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        day = datetime.date(2026, 11, 21)
        group = GroupProfile.objects.create(name="Solver-Abreise")
        PastStay.objects.create(
            group=group, year=2025, guest_count=180, k_count=4, s_count=2,
            arrival_meal="FR", departure_meal="FR",
        )
        Booking.objects.create(
            group_profile=group, custom_name=group.name,
            start_date=day - datetime.timedelta(days=2), end_date=day,
            guest_count=180,
        )
        for index in range(3):
            user = CustomUser.objects.create_user(f"departure-{index}@test.local", "password")
            EmployeeProfile.objects.create(
                user=user, short_name=f"Departure {index}", role_type="FEST",
                skills=["S", "FD", "H", "HL", "K"], can_m=False, max_days_month=31,
            )

        from unittest.mock import patch
        from apps.common.services.solver_engine import ermittle_tages_bedarfe
        day_needs, day_info = ermittle_tages_bedarfe([day], [Booking.objects.get(group_profile=group)])
        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", return_value=(day_needs, day_info)):
            ok, message = berechne_monatsplan_in_db(2026, 11, preserve_manual=False)
        self.assertTrue(ok, message)

        assignments = DailyShiftAssignment.objects.filter(roster__year=2026, roster__month=11, date=day)
        dishwashers = [a for a in assignments if a.slot1 == "S" or a.slot2 == "S"]
        self.assertEqual(len(dishwashers), 1, f"Es wurden {len(dishwashers)} Spüler erzeugt: {[(a.slot1, a.slot2) for a in dishwashers]}")
        self.assertEqual(dishwashers[0].slot1, "S")
        self.assertNotEqual(dishwashers[0].slot2, "S")


class EmploymentPeriodSolverTests(TestCase):
    def test_solver_does_not_assign_before_employment_start(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("employment-solver@test.local", "password"),
            short_name="Employment", role_type="FEST", skills=["K"], max_days_month=31,
            max_consecutive_days=31, employment_start_date=datetime.date(2026, 9, 15),
        )
        day = datetime.date(2026, 9, 14)

        def demand(dates, _bookings):
            return (
                {current.isoformat(): ({"K": 1} if current == day else {}) for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 9, preserve_manual=False)

        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=2026, month=9)
        assignment = DailyShiftAssignment.objects.get(roster=roster, employee=employee, date=day)
        self.assertNotEqual(assignment.slot1, "K")


class WeeklyHoursSolverTests(TestCase):
    def test_half_day_target_stays_five_days_and_zero_hours_target_is_zero(self):
        from apps.common.services.solver_engine import _weekly_workday_goal

        half_day = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("half-day-hours@test.local", "password"),
            short_name="Half day", weekly_hours=20, only_half_day=True,
        )
        zero_hours = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("zero-hours@test.local", "password"),
            short_name="Zero hours", weekly_hours=0,
        )
        week_start = datetime.date(2027, 2, 1)

        self.assertEqual(_weekly_workday_goal(half_day, week_start), 5)
        self.assertEqual(_weekly_workday_goal(zero_hours, week_start), 0)

    def test_weekly_workday_target_changes_from_four_to_five(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("weekly-hours-solver@test.local", "password"),
            short_name="Weekly", role_type="FEST", skills=["K"], weekly_hours=32,
            max_days_month=31, max_consecutive_days=31,
        )
        employee.hours_changes.create(effective_from=datetime.date(2027, 2, 1), weekly_hours=40)

        def demand(dates, _bookings):
            return (
                {current.isoformat(): {"K": 1} for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        def solve_and_count(year, month, first_day, last_day):
            with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
                ok, message = berechne_monatsplan_in_db(year, month, preserve_manual=False)
            self.assertTrue(ok, message)
            roster = MonthlyRoster.objects.get(year=year, month=month)
            return DailyShiftAssignment.objects.filter(
                roster=roster, employee=employee, date__range=(first_day, last_day), slot1="K",
            ).count()

        four_days = solve_and_count(2027, 1, datetime.date(2027, 1, 11), datetime.date(2027, 1, 17))
        five_days = solve_and_count(2027, 2, datetime.date(2027, 2, 8), datetime.date(2027, 2, 14))

        self.assertEqual(four_days, 4)
        self.assertEqual(five_days, 5)

    def test_chef_zero_hours_change_stops_work_on_effective_date(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("chef-zero-hours@test.local", "password"),
            short_name="Chef Zero", role_type="CHEF", skills=["K"], weekly_hours=40,
            max_days_month=31, max_consecutive_days=31,
        )
        employee.hours_changes.create(effective_from=datetime.date(2026, 12, 19), weekly_hours=0)

        def demand(dates, _bookings):
            return (
                {current.isoformat(): {"K": 1} for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 12, preserve_manual=False)

        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=2026, month=12)
        assignments = list(DailyShiftAssignment.objects.filter(roster=roster, employee=employee).order_by("date"))
        effective_date = datetime.date(2026, 12, 19)
        before_change = [assignment for assignment in assignments if assignment.date < effective_date]
        after_change = [assignment for assignment in assignments if assignment.date >= effective_date]

        self.assertTrue(any(assignment.slot1 == "K" for assignment in before_change))
        self.assertEqual(len(after_change), 13)
        self.assertTrue(all((assignment.slot1, assignment.slot2) == ("F", "-") for assignment in after_change))

    def test_chef_reduced_hours_change_scales_weekly_workdays(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("chef-reduced-hours@test.local", "password"),
            short_name="Chef Reduced", role_type="CHEF", skills=["K"], weekly_hours=40,
            max_days_month=31, max_consecutive_days=31,
        )
        employee.hours_changes.create(effective_from=datetime.date(2026, 12, 19), weekly_hours=16)

        def demand(dates, _bookings):
            return (
                {current.isoformat(): {"K": 1} for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 12, preserve_manual=False)

        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=2026, month=12)
        assignments = DailyShiftAssignment.objects.filter(roster=roster, employee=employee, slot1="K")
        before_change_week = assignments.filter(date__range=(datetime.date(2026, 12, 7), datetime.date(2026, 12, 13)))
        transition_week = assignments.filter(date__range=(datetime.date(2026, 12, 14), datetime.date(2026, 12, 20)))
        reduced_week = assignments.filter(date__range=(datetime.date(2026, 12, 21), datetime.date(2026, 12, 27)))

        self.assertEqual(before_change_week.count(), 5)
        self.assertEqual(transition_week.count(), 4)
        self.assertEqual(reduced_week.count(), 2)

    def test_zero_weekly_hours_do_not_block_on_call_roles(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        employee = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("mini-zero-hours@test.local", "password"),
            short_name="Mini Zero", role_type="MINI", skills=["K"], weekly_hours=0,
            max_days_month=31, max_consecutive_days=31,
        )
        target_day = datetime.date(2026, 12, 19)

        def demand(dates, _bookings):
            return (
                {current.isoformat(): ({"K": 1} if current == target_day else {}) for current in dates},
                {current.isoformat(): {} for current in dates},
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2026, 12, preserve_manual=False)

        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=2026, month=12)
        assignment = DailyShiftAssignment.objects.get(roster=roster, employee=employee, date=target_day)
        self.assertEqual(assignment.slot1, "K")


class LeitungSolverPriorityTests(TestCase):
    year = 2026
    month = 2
    day = datetime.date(2026, 2, 1)

    def setUp(self):
        self.fsj = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("fsj-priority@test.local", "password"),
            short_name="FSJ Küche", role_type="FSJ", skills=["K"], can_m=False,
        )
        self.mini = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("mini-priority@test.local", "password"),
            short_name="Mini Küche", role_type="MINI", skills=["K"], can_m=False, max_days_month=28,
        )
        self.leitung = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("leitung-priority@test.local", "password"),
            short_name="Leitung Küche", role_type="LEITUNG", skills=["K"], can_m=False,
        )

    def _demand(self, dates, _bookings, settings_object=None):
        return (
            {day.isoformat(): ({"K": 1} if day == self.day else {}) for day in dates},
            {day.isoformat(): {} for day in dates},
        )

    def _solve(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", self._demand):
            ok, message = berechne_monatsplan_in_db(self.year, self.month)
        self.assertTrue(ok, message)
        return MonthlyRoster.objects.get(year=self.year, month=self.month)

    def test_leitung_is_dash_normally_and_used_after_fsj_and_mini_before_uncovered(self):
        roster = self._solve()
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.fsj, date=self.day).slot1,
            "K",
        )
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.leitung, date=self.day + datetime.timedelta(days=1)).slot1,
            "-",
        )

        AbsenceRequest.objects.create(
            employee=self.fsj, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day,
        )
        roster = self._solve()
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.mini, date=self.day).slot1,
            "K",
        )

        AbsenceRequest.objects.create(
            employee=self.mini, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day,
        )
        roster = self._solve()
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.leitung, date=self.day).slot1,
            "K",
        )
        self.assertNotIn("2026-02-01: 1xK", roster.error_message)


class GreenProjectDisplayTests(TestCase):
    def test_green_project_is_labeled_distinctly(self):
        assignment = DailyShiftAssignment(slot1="P_gruen", slot2="-")
        self.assertEqual(assignment.display_code, "P (Azubi)")
        self.assertEqual(assignment.color_key, "P_gruen")


class InitialTableAndSwapTests(TestCase):
    def setUp(self):
        self.admin = CustomUser.objects.create_user("leitung@test.local", "password", is_staff=True)
        self.u1 = CustomUser.objects.create_user("anna@test.local", "password")
        self.u2 = CustomUser.objects.create_user("paul@test.local", "password")
        self.emp1 = EmployeeProfile.objects.create(user=self.u1, short_name="Anna", role_type="FSJ")
        self.emp2 = EmployeeProfile.objects.create(user=self.u2, short_name="Paul", role_type="AZUBI")

    def test_guest_count_sums_parallel_bookings_instead_of_listing_each_group(self):
        from apps.bookings.models import Booking
        from apps.roster.services import format_booking_columns

        day = datetime.date(2026, 11, 10)
        first = Booking.objects.create(
            custom_name="Gruppe A",
            start_date=day,
            end_date=day,
            guest_count=20,
        )
        second = Booking.objects.create(
            custom_name="Gruppe B",
            start_date=day,
            end_date=day,
            guest_count=30,
        )

        columns = format_booking_columns(day, [first, second])

        self.assertEqual(columns["guests"], "50")
        self.assertEqual(columns["groups"], "Gruppe A / Gruppe B")

    def test_guest_count_is_blank_without_bookings_and_preserves_single_booking(self):
        from apps.bookings.models import Booking
        from apps.roster.services import format_booking_columns

        day = datetime.date(2026, 11, 10)
        self.assertEqual(format_booking_columns(day, [])["guests"], "")

        booking = Booking.objects.create(
            custom_name="Gruppe A",
            start_date=day,
            end_date=day,
            guest_count=20,
        )
        self.assertEqual(format_booking_columns(day, [booking])["guests"], "20")

    def test_initial_table_visible_for_staff_before_generation_with_absences(self):
        from apps.absences.models import AbsenceRequest
        AbsenceRequest.objects.create(
            employee=self.emp2,
            absence_type="SC",
            start_date=datetime.date(2026, 11, 3),
            end_date=datetime.date(2026, 11, 3),
            status="APPROVED",
            reason="Berufsschule",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 11]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="roster-table"')
        self.assertContains(response, "Anna")
        self.assertContains(response, "Paul")
        self.assertContains(response, "SC")
        self.assertContains(response, "Plan generieren")

    def test_clear_roster_removes_all_shifts_but_keeps_wishes_and_unpublishes(self):
        from apps.absences.models import AbsenceRequest
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY", is_published=True)
        DailyShiftAssignment.objects.create(
            roster=roster, employee=self.emp1, date=datetime.date(2026, 9, 10), slot1="K", slot2="H"
        )
        wish = AbsenceRequest.objects.create(
            employee=self.emp1,
            absence_type="U",
            start_date=datetime.date(2026, 9, 10),
            end_date=datetime.date(2026, 9, 11),
            status="APPROVED",
            reason="Urlaubswunsch",
        )
        direct_entry = AbsenceRequest.objects.create(
            employee=self.emp2,
            absence_type="SC",
            start_date=datetime.date(2026, 9, 12),
            end_date=datetime.date(2026, 9, 12),
            status="APPROVED",
            reason="Direkt im Dienstplan eingetragen",
        )

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("clear_roster", args=[2026, 9])).status_code, 405)
        response = self.client.post(reverse("clear_roster", args=[2026, 9]))
        self.assertEqual(response.status_code, 302)

        roster.refresh_from_db()
        self.assertEqual(roster.status, "EMPTY")
        self.assertFalse(roster.is_published)
        self.assertFalse(DailyShiftAssignment.objects.filter(roster=roster).exists())
        self.assertTrue(AbsenceRequest.objects.filter(pk=wish.pk).exists())
        self.assertFalse(AbsenceRequest.objects.filter(pk=direct_entry.pk).exists())

    def test_clear_roster_does_not_interrupt_calculation(self):
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="CALCULATING")
        DailyShiftAssignment.objects.create(
            roster=roster, employee=self.emp1, date=datetime.date(2026, 9, 10), slot1="K", slot2="H"
        )
        self.client.force_login(self.admin)
        self.client.post(reverse("clear_roster", args=[2026, 9]))
        roster.refresh_from_db()
        self.assertEqual(roster.status, "CALCULATING")
        self.assertTrue(DailyShiftAssignment.objects.filter(roster=roster).exists())

    def test_bulk_save_updates_multiple_shifts_and_syncs_absence(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("bulk_save_shifts_api", args=[2026, 9]),
            data=json.dumps({
                "shifts": [
                    {"date": "2026-09-10", "employee_id": self.emp1.id},
                    {"date": "2026-09-11", "employee_id": self.emp2.id},
                ],
                "slot1": "F", "slot2": "-", "has_m": False,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["shifts"]), 2)
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster__year=2026, roster__month=9, employee=self.emp1,
                                             date=datetime.date(2026, 9, 10)).slot1,
            "F",
        )

        invalid = self.client.post(
            reverse("bulk_save_shifts_api", args=[2026, 9]),
            data=json.dumps({"shifts": [{"date": "2026-10-01", "employee_id": self.emp1.id}], "slot1": "F"}),
            content_type="application/json",
        )
        self.assertEqual(invalid.status_code, 400)

    def test_save_absence_in_roster_and_drag_drop_swap_same_day(self):
        from apps.absences.models import AbsenceRequest
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        DailyShiftAssignment.objects.create(
            roster=roster, employee=self.emp1, date=datetime.date(2026, 9, 10),
            slot1="K", slot2="H", has_m=True,
        )
        DailyShiftAssignment.objects.create(
            roster=roster, employee=self.emp2, date=datetime.date(2026, 9, 10),
            slot1="S", slot2="S", has_m=False,
        )

        # Nicht-Staff darf nicht tauschen
        self.client.force_login(self.u1)
        res_unauth = self.client.post(
            reverse("swap_shift_api", args=[2026, 9]),
            data=json.dumps({"date": "2026-09-10", "source_employee_id": self.emp1.id, "target_employee_id": self.emp2.id}),
            content_type="application/json",
        )
        self.assertEqual(res_unauth.status_code, 302)

        # Staff tauscht Schichten zwischen Anna und Paul am 10.09.
        self.client.force_login(self.admin)
        res_swap = self.client.post(
            reverse("swap_shift_api", args=[2026, 9]),
            data=json.dumps({"date": "2026-09-10", "source_employee_id": self.emp1.id, "target_employee_id": self.emp2.id}),
            content_type="application/json",
        )
        self.assertEqual(res_swap.status_code, 200)
        body = res_swap.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["source"]["display_code"], "S")
        self.assertEqual(body["target"]["display_code"], "M/K/H")
        self.assertFalse(body["prev_source_manual"])
        self.assertFalse(body["prev_target_manual"])

        a1 = DailyShiftAssignment.objects.get(roster=roster, employee=self.emp1, date=datetime.date(2026, 9, 10))
        a2 = DailyShiftAssignment.objects.get(roster=roster, employee=self.emp2, date=datetime.date(2026, 9, 10))
        self.assertEqual((a1.slot1, a1.slot2, a1.has_m, a1.is_manually_edited), ("S", "S", False, True))
        self.assertEqual((a2.slot1, a2.slot2, a2.has_m, a2.is_manually_edited), ("K", "H", True, True))

        undo = self.client.post(
            reverse("swap_shift_api", args=[2026, 9]),
            data=json.dumps({
                "date": "2026-09-10", "source_employee_id": self.emp1.id,
                "target_employee_id": self.emp2.id, "source_manual": False, "target_manual": False,
            }),
            content_type="application/json",
        )
        self.assertEqual(undo.status_code, 200)
        a1.refresh_from_db()
        a2.refresh_from_db()
        self.assertFalse(a1.is_manually_edited)
        self.assertFalse(a2.is_manually_edited)
        self.assertFalse(undo.json()["source"]["is_manually_edited"])
        self.assertFalse(undo.json()["target"]["is_manually_edited"])

        # Direkter Eintrag von Urlaub (U) im Dienstplan legt genehmigte Abwesenheit an
        res_u = self.client.post(
            reverse("save_shift_api", args=[2026, 9]),
            data=json.dumps({"date": "2026-09-12", "employee_id": self.emp1.id, "slot1": "U", "slot2": "-", "has_m": False}),
            content_type="application/json",
        )
        self.assertEqual(res_u.status_code, 200)
        self.assertTrue(
            AbsenceRequest.objects.filter(
                employee=self.emp1, absence_type="U", status="APPROVED",
                start_date=datetime.date(2026, 9, 12), end_date=datetime.date(2026, 9, 12),
            ).exists()
        )

    def test_ferienhelfer_without_explicit_presence_is_not_available(self):
        holiday_user = CustomUser.objects.create_user("holiday@test.local", "password")
        holiday = EmployeeProfile.objects.create(user=holiday_user, short_name="Holiday", role_type="FERIE", skills=["K"])
        self.assertFalse(holiday.is_available_on(datetime.date(2026, 9, 1)))

    def test_month_view_marks_ferienhelfer_presence_range(self):
        holiday_user = CustomUser.objects.create_user("present@test.local", "password")
        holiday = EmployeeProfile.objects.create(
            user=holiday_user, short_name="Present", role_type="FERIE",
            availability_periods=[{"start": "2026-09-05", "end": "2026-09-08"}],
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        rows = {row["date"]: row for row in response.context["days_rows"]}
        cells = {cell["employee_id"]: cell for cell in rows[datetime.date(2026, 9, 5)]["cells"]}
        self.assertTrue(cells[holiday.id]["is_available"])
        self.assertContains(response, "Present")
        self.assertNotContains(response, "availability-mark")

    def test_ferienhelfer_without_presence_in_month_is_not_in_roster_view(self):
        holiday_user = CustomUser.objects.create_user("not-this-month@test.local", "password")
        holiday = EmployeeProfile.objects.create(
            user=holiday_user, short_name="NotThisMonth", role_type="FERIE",
            availability_periods=[{"start": "2026-10-01", "end": "2026-10-10"}],
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertNotIn(holiday.id, [employee.id for employee in response.context["employees"]])
        self.assertFalse(any(cell["employee_id"] == holiday.id for row in response.context["days_rows"] for cell in row["cells"]))

    def test_ferienhelfer_manual_shift_outside_presence_is_rejected(self):
        holiday_user = CustomUser.objects.create_user("absent@test.local", "password")
        holiday = EmployeeProfile.objects.create(user=holiday_user, short_name="Absent", role_type="FERIE", skills=["K"])
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("save_shift_api", args=[2026, 9]),
            data=json.dumps({"employee_id": holiday.id, "date": "2026-09-10", "slot1": "K", "slot2": "-", "has_m": False}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(DailyShiftAssignment.objects.filter(employee=holiday, date="2026-09-10").exists())

    def test_half_dishwasher_needs_the_correct_slot(self):
        from apps.roster.services import compute_uncovered_for_day

        morning = {"S_halb": 1}
        evening = {"S_abend": 1}
        self.assertEqual(compute_uncovered_for_day(morning, [DailyShiftAssignment(slot1="S", slot2="-")]), [])
        self.assertEqual(compute_uncovered_for_day(morning, [DailyShiftAssignment(slot1="F", slot2="S")]), ["S"])
        self.assertEqual(compute_uncovered_for_day(evening, [DailyShiftAssignment(slot1="F", slot2="S")]), [])
        self.assertEqual(compute_uncovered_for_day(evening, [DailyShiftAssignment(slot1="S", slot2="-")]), ["S"])

    def test_half_dishwasher_flexible_need_is_covered_in_either_slot(self):
        from apps.roster.services import compute_uncovered_for_day

        need = {"S_halb_flex": 1}
        self.assertEqual(compute_uncovered_for_day(need, [DailyShiftAssignment(slot1="F", slot2="S")]), [])
        self.assertEqual(compute_uncovered_for_day(need, [DailyShiftAssignment(slot1="F", slot2="-")]), ["S"])

    def test_weekend_row_css_does_not_override_shift_cells_and_slot2_fallback_style(self):
        self.assertIn("bg-blue-600", get_shift_style("-", False, "FD"))
        self.assertIn("bg-blue-600", get_shift_style("F", False, "FD"))
        MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 9]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ".weekend-row td:not(.shift-cell)")

    def test_ferienhelfer_short_presence_does_not_get_full_month_work_target(self):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        self.emp1.role_type = "FERIE"
        self.emp1.availability_periods = [{"start": "2026-11-10", "end": "2026-11-14"}]
        self.emp1.skills = ["K", "H"]
        self.emp1.save()
        self.emp2.skills = ["K", "H"]
        self.emp2.save()

        ok, message = berechne_monatsplan_in_db(2026, 11)

        self.assertTrue(ok, message)
        work_days = DailyShiftAssignment.objects.filter(
            roster__year=2026,
            roster__month=11,
            employee=self.emp1,
        ).exclude(slot1__in=["F", "-", "U", "KR"]).values_list("date", flat=True)
        self.assertTrue(all(datetime.date(2026, 11, 10) <= day <= datetime.date(2026, 11, 14) for day in work_days))

    def test_solver_low_occupancy_month_remains_feasible_with_free_days(self):
        from ortools.sat.python import cp_model
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        real_solver_cls = cp_model.CpSolver

        def fast_solver_factory():
            solver = real_solver_cls()
            orig_solve = solver.Solve

            def solve_with_short_limit(model):
                solver.parameters.max_time_in_seconds = 5.0
                return orig_solve(model)

            solver.Solve = solve_with_short_limit
            return solver

        self.emp1.skills = ["K", "H"]
        self.emp1.save()
        self.emp2.skills = ["K", "H"]
        self.emp2.save()
        with patch("apps.common.services.solver_service.cp_model.CpSolver", side_effect=fast_solver_factory):
            ok, msg = berechne_monatsplan_in_db(2026, 11)
        self.assertTrue(ok, msg)
        roster = MonthlyRoster.objects.get(year=2026, month=11)
        self.assertEqual(roster.status, "READY")
        self.assertEqual(
            DailyShiftAssignment.objects.filter(roster=roster, employee=self.emp1).count(),
            30,
        )

    def test_failed_and_calculating_roster_render_error_box_and_polling_pending_toast(self):
        self.client.force_login(self.admin)
        calculating = MonthlyRoster.objects.create(year=2026, month=12, status="CALCULATING")
        calc_response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 12]))
        self.assertEqual(calc_response.status_code, 200)
        self.assertContains(calc_response, "window._rosterStatusTimer")
        self.assertContains(calc_response, "pendingToast")
        self.assertContains(calc_response, "2500")
        self.assertNotContains(calc_response, "10000")

        calculating.status = "FAILED"
        calculating.error_message = "Nicht genügend Küche-Personal am 24.12."
        calculating.save(update_fields=["status", "error_message"])
        failed_response = self.client.get(reverse("monatsplan_ansicht", args=[2026, 12]))
        self.assertEqual(failed_response.status_code, 200)
        self.assertContains(failed_response, "Dienstplan-Berechnung fehlgeschlagen")
        self.assertContains(failed_response, "Nicht genügend Küche-Personal am 24.12.")
        self.assertContains(failed_response, 'role="alert"')

        status_response = self.client.get(reverse("roster_status_api", args=[2026, 12]))
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.json(), {
            "status": "FAILED",
            "error_message": "Nicht genügend Küche-Personal am 24.12.",
        })
