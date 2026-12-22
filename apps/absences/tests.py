import datetime
import json

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.users.models import CustomUser, EmployeeProfile
from .models import AbsenceRequest, OpenShiftGap, ReplacementRequest, WishBlock


class AbsenceBoardWorkflowTests(TestCase):
    def setUp(self):
        self.leitung = CustomUser.objects.create_user("leitung@test.local", "password", is_staff=True)
        self.worker = CustomUser.objects.create_user("lisa@test.local", "password")
        self.emp = EmployeeProfile.objects.create(user=self.worker, short_name="Lisa", role_type="AZUBI")

    def test_staff_absence_drawer_partial_preserves_full_page_and_redirects_after_save(self):
        self.client.force_login(self.leitung)
        url = reverse("absence_create")

        regular = self.client.get(url, {"drawer": "1"})
        self.assertEqual(regular.status_code, 200)
        self.assertTemplateUsed(regular, "absences/absence_form.html")

        drawer = self.client.get(url, {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "absences/_absence_form_drawer.html")
        self.assertContains(drawer, 'data-drawer-form')

        response = self.client.post(
            f"{url}?drawer=1&next=%2Fverwaltung%2Fabwesenheiten%2F",
            {"employee": self.emp.pk, "absence_type": "U", "start_date": "2026-10-12", "end_date": "2026-10-13"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], reverse("absence_list"))
        self.assertTrue(AbsenceRequest.objects.filter(employee=self.emp, status="APPROVED").exists())

    def test_absence_sorting_keeps_pending_first_and_filter_query(self):
        self.client.force_login(self.leitung)
        pending = AbsenceRequest.objects.create(employee=self.emp, absence_type="F", status="PENDING", start_date=datetime.date.today() - datetime.timedelta(days=1), end_date=datetime.date.today())
        AbsenceRequest.objects.create(employee=self.emp, absence_type="U", status="APPROVED", start_date=datetime.date.today(), end_date=datetime.date.today())
        response = self.client.get(reverse("absence_board"), {"current": "0", "sort": "period", "dir": "asc"})
        self.assertEqual(response.context["absences"][0], pending)
        self.assertContains(response, "current=0")
        self.assertContains(response, "sort=employee")

    def test_wish_block_management_is_offered_in_drawer_with_current_count(self):
        from django.utils import timezone

        WishBlock.objects.create(
            start_date=timezone.localdate() + datetime.timedelta(days=3),
            end_date=timezone.localdate() + datetime.timedelta(days=4),
            reason="Teamfreizeit",
        )
        WishBlock.objects.create(
            start_date=timezone.localdate() - datetime.timedelta(days=5),
            end_date=timezone.localdate() - datetime.timedelta(days=3),
            reason="Vergangen",
        )
        self.client.force_login(self.leitung)

        board = self.client.get(reverse("absence_list"))
        self.assertContains(board, "Freiwunschsperren (1)")
        self.assertNotContains(board, "Sperre anlegen")
        self.assertNotContains(board, "Teamfreizeit")

        drawer = self.client.get(reverse("wish_block_manage"), {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(drawer.status_code, 200)
        self.assertTemplateUsed(drawer, "absences/_wish_block_drawer.html")
        self.assertContains(drawer, "Teamfreizeit")
        self.assertNotContains(drawer, "Vergangen")

    def test_wish_block_can_be_created_and_deleted_from_drawer(self):
        from django.utils import timezone

        self.client.force_login(self.leitung)
        start = timezone.localdate() + datetime.timedelta(days=10)
        response = self.client.post(
            f"{reverse('wish_block_create')}?drawer=1",
            {"start_date": start.isoformat(), "end_date": (start + datetime.timedelta(days=2)).isoformat(), "reason": "Schulferien"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], reverse("absence_list"))
        block = WishBlock.objects.get(reason="Schulferien")
        self.assertEqual(block.created_by, self.leitung)

        response = self.client.post(
            f"{reverse('wish_block_delete', args=[block.pk])}?drawer=1",
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], reverse("absence_list"))
        self.assertFalse(WishBlock.objects.filter(pk=block.pk).exists())

    def test_staff_can_create_single_day_wish_block_without_end_date(self):
        from django.utils import timezone

        self.client.force_login(self.leitung)
        start = timezone.localdate() + datetime.timedelta(days=10)

        response = self.client.post(reverse("wish_block_create"), {
            "start_date": start.isoformat(), "reason": "Einzelner Tag",
        })

        self.assertEqual(response.status_code, 302)
        block = WishBlock.objects.get(reason="Einzelner Tag")
        self.assertEqual(block.end_date, start)
        drawer = self.client.get(reverse("wish_block_manage"), {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertContains(drawer, "Optional – leer lassen für einen einzelnen Tag")
        end_field = drawer.context["wish_block_form"]["end_date"]
        self.assertFalse(end_field.field.required)
        self.assertNotIn("required", end_field.as_widget())

    def test_non_staff_cannot_open_wish_block_drawer(self):
        self.client.force_login(self.worker)

        response = self.client.get(reverse("wish_block_manage"), {"drawer": "1"}, HTTP_HX_REQUEST="true")

        self.assertEqual(response.status_code, 302)

    def test_employee_can_submit_and_withdraw_pending_wish(self):
        self.client.force_login(self.worker)
        res_get = self.client.get(reverse("absence_board"))
        self.assertEqual(res_get.status_code, 200)
        self.assertContains(res_get, "Urlaub, Schule")

        res_post = self.client.post(reverse("absence_board"), {
            "absence_type": "F",
            "start_date": "2026-09-15",
            "end_date": "2026-09-16",
            "reason": "Hochzeit",
        })
        self.assertEqual(res_post.status_code, 302)
        ab = AbsenceRequest.objects.get()
        self.assertEqual(ab.employee, self.emp)
        self.assertEqual(ab.status, "PENDING")

        # Mitarbeiter darf nicht selbst genehmigen
        self.assertEqual(self.client.post(reverse("absence_approve", args=[ab.pk])).status_code, 302)
        ab.refresh_from_db()
        self.assertEqual(ab.status, "PENDING")

        # Mitarbeiter kann eigenen offenen Wunsch zurückziehen
        res_withdraw = self.client.post(reverse("absence_withdraw", args=[ab.pk]))
        self.assertEqual(res_withdraw.status_code, 302)
        self.assertFalse(AbsenceRequest.objects.filter(pk=ab.pk).exists())

    def test_employee_free_wish_overlapping_wish_block_is_rejected(self):
        from django.utils import timezone
        from .models import WishBlock

        block_start = timezone.localdate() + datetime.timedelta(days=10)
        WishBlock.objects.create(
            start_date=block_start,
            end_date=block_start + datetime.timedelta(days=2),
            reason="Jugendgruppe Nord 180 Gäste",
        )
        self.client.force_login(self.worker)
        response = self.client.post(reverse("absence_board"), {
            "absence_type": "F",
            "start_date": (block_start - datetime.timedelta(days=1)).isoformat(),
            "end_date": block_start.isoformat(),
            "reason": "Freiwunsch",
        })

        self.assertFalse(AbsenceRequest.objects.filter(employee=self.emp, absence_type="F").exists())
        self.assertContains(response, "Jugendgruppe Nord 180 Gäste")
        self.assertContains(response, block_start.strftime("%d.%m.%Y"))

        htmx_response = self.client.post(
            reverse("absence_board"),
            {
                "absence_type": "F",
                "start_date": block_start.isoformat(),
                "end_date": (block_start + datetime.timedelta(days=1)).isoformat(),
                "reason": "Freiwunsch",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(htmx_response.status_code, 422)
        toast = json.loads(htmx_response["HX-Trigger"])["app:toast"]
        self.assertIn("Jugendgruppe Nord 180 Gäste", toast["message"])

    def test_vacation_is_only_blocked_when_wish_block_requests_it(self):
        from django.utils import timezone
        from .models import WishBlock

        first_date = timezone.localdate() + datetime.timedelta(days=15)
        WishBlock.objects.create(start_date=first_date, end_date=first_date, reason="Nur Freiwünsche")
        self.client.force_login(self.worker)
        allowed = self.client.post(reverse("absence_board"), {
            "absence_type": "U", "start_date": first_date.isoformat(), "end_date": first_date.isoformat(),
        })
        self.assertEqual(allowed.status_code, 302)
        self.assertTrue(AbsenceRequest.objects.filter(employee=self.emp, absence_type="U", start_date=first_date).exists())

        blocked_date = first_date + datetime.timedelta(days=3)
        WishBlock.objects.create(
            start_date=blocked_date,
            end_date=blocked_date + datetime.timedelta(days=1),
            reason="Ferienwoche",
            block_vacation=True,
        )
        blocked = self.client.post(reverse("absence_board"), {
            "absence_type": "U",
            "start_date": (blocked_date - datetime.timedelta(days=1)).isoformat(),
            "end_date": blocked_date.isoformat(),
        })
        self.assertEqual(blocked.status_code, 200)
        self.assertFalse(AbsenceRequest.objects.filter(employee=self.emp, absence_type="U", start_date=blocked_date - datetime.timedelta(days=1)).exists())
        self.assertContains(blocked, "Ferienwoche")

    def test_school_wish_is_not_blocked(self):
        from django.utils import timezone
        from .models import WishBlock

        school_date = timezone.localdate() + datetime.timedelta(days=12)
        WishBlock.objects.create(
            start_date=school_date, end_date=school_date, reason="Betriebsausflug", block_vacation=True,
        )
        self.client.force_login(self.worker)
        response = self.client.post(reverse("absence_board"), {
            "absence_type": "SC", "start_date": school_date.isoformat(), "end_date": school_date.isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AbsenceRequest.objects.filter(employee=self.emp, absence_type="SC", start_date=school_date).exists())

    def test_staff_can_create_and_delete_wish_blocks_but_employee_cannot(self):
        from django.utils import timezone
        from .models import WishBlock

        start = timezone.localdate() + datetime.timedelta(days=20)
        data = {
            "start_date": start.isoformat(),
            "end_date": (start + datetime.timedelta(days=2)).isoformat(),
            "reason": "Jugendgruppe Nord 180 Gäste",
            "block_vacation": "on",
        }
        self.client.force_login(self.worker)
        self.assertEqual(self.client.post(reverse("wish_block_create"), data).status_code, 302)
        self.assertEqual(self.client.post(reverse("wish_block_delete", args=[1])).status_code, 302)
        self.assertFalse(WishBlock.objects.exists())
        self.assertNotContains(self.client.get(reverse("absence_board")), "Sperre anlegen")

        self.client.force_login(self.leitung)
        self.assertContains(self.client.get(reverse("absence_board")), "Freiwunschsperren")
        response = self.client.post(reverse("wish_block_create"), data)
        self.assertEqual(response.status_code, 302)
        block = WishBlock.objects.get()
        self.assertEqual(block.created_by, self.leitung)
        self.assertTrue(block.block_vacation)
        self.assertContains(self.client.get(reverse("absence_board")), "Freiwunschsperren (1)")
        drawer = self.client.get(reverse("wish_block_manage"), {"drawer": "1"}, HTTP_HX_REQUEST="true")
        self.assertContains(drawer, "Jugendgruppe Nord 180 Gäste")

        response = self.client.post(reverse("wish_block_delete", args=[block.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(WishBlock.objects.exists())

    def test_staff_direct_absence_can_override_wish_block(self):
        from django.utils import timezone
        from .models import WishBlock

        blocked_date = timezone.localdate() + datetime.timedelta(days=18)
        WishBlock.objects.create(start_date=blocked_date, end_date=blocked_date, reason="Ausnahme nötig")
        self.client.force_login(self.leitung)
        response = self.client.post(reverse("absence_board"), {
            "employee": self.emp.pk,
            "absence_type": "F",
            "start_date": blocked_date.isoformat(),
            "end_date": blocked_date.isoformat(),
            "reason": "Manuelle Ausnahme",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AbsenceRequest.objects.filter(
            employee=self.emp, absence_type="F", status="APPROVED", reason="Manuelle Ausnahme",
        ).exists())

    def test_active_wish_blocks_are_shown_on_wishes_and_roster_pages(self):
        from django.utils import timezone
        from .models import WishBlock

        blocked_date = timezone.localdate() + datetime.timedelta(days=5)
        WishBlock.objects.create(
            start_date=blocked_date, end_date=blocked_date, reason="Hausgruppe",
        )
        self.client.force_login(self.worker)
        wishes_response = self.client.get(reverse("absence_board"))
        self.assertContains(wishes_response, "Hausgruppe")

        MonthlyRoster.objects.create(
            year=blocked_date.year, month=blocked_date.month, status="READY", is_published=True,
        )
        roster_response = self.client.get(reverse("monatsplan_ansicht", args=[blocked_date.year, blocked_date.month]))
        self.assertContains(roster_response, "Hausgruppe")

    def test_wish_list_shows_current_entries_by_default_and_can_show_archive(self):
        today = datetime.date.today()
        current = AbsenceRequest.objects.create(employee=self.emp, absence_type="U", start_date=today, end_date=today, status="PENDING", reason="Aktuell")
        old = AbsenceRequest.objects.create(employee=self.emp, absence_type="F", start_date=today - datetime.timedelta(days=3), end_date=today - datetime.timedelta(days=1), status="PENDING", reason="Archiv")
        self.client.force_login(self.worker)

        response = self.client.get(reverse("absence_board"))
        self.assertContains(response, current.reason)
        self.assertNotContains(response, old.reason)
        response = self.client.get(reverse("absence_board"), {"current": "0"})
        self.assertContains(response, old.reason)

    def test_wish_list_current_month_filter_shows_recently_ended_entries(self):
        from unittest.mock import patch

        today = datetime.date(2026, 12, 17)
        recent = AbsenceRequest.objects.create(
            employee=self.emp, absence_type="U", start_date=datetime.date(2026, 12, 2),
            end_date=datetime.date(2026, 12, 9), status="APPROVED", reason="Diesen Monat",
        )
        older = AbsenceRequest.objects.create(
            employee=self.emp, absence_type="U", start_date=datetime.date(2026, 11, 2),
            end_date=datetime.date(2026, 11, 9), status="APPROVED", reason="Vormonat",
        )
        self.client.force_login(self.worker)

        with patch("django.utils.timezone.localdate", return_value=today):
            response = self.client.get(reverse("absence_board"), {"current": "2"})

        self.assertIn(recent, response.context["absences"])
        self.assertNotIn(older, response.context["absences"])
        self.assertContains(response, "Aktueller Monat &amp; zukünftig")

    def test_editing_approved_absence_clears_old_roster_dates(self):
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        absence = AbsenceRequest.objects.create(
            employee=self.emp,
            absence_type="U",
            start_date=datetime.date(2026, 9, 5),
            end_date=datetime.date(2026, 9, 6),
            status="APPROVED",
        )
        for day in (5, 6):
            DailyShiftAssignment.objects.create(
                roster=roster, employee=self.emp, date=datetime.date(2026, 9, day),
                slot1="U", slot2="-", is_manually_edited=True,
            )

        self.client.force_login(self.leitung)
        response = self.client.post(reverse("absence_edit", args=[absence.pk]), {
            "employee": self.emp.pk,
            "absence_type": "U",
            "start_date": "2026-09-10",
            "end_date": "2026-09-10",
            "status": "APPROVED",
            "reason": "Verschoben",
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 5)).slot1,
            "F",
        )
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 6)).slot1,
            "F",
        )
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 10)).slot1,
            "U",
        )

    def test_htmx_absence_actions_return_row_toast_and_oob_badges(self):
        absence = AbsenceRequest.objects.create(employee=self.emp, absence_type="U", start_date=datetime.date.today(), end_date=datetime.date.today(), status="PENDING")
        self.client.force_login(self.leitung)
        response = self.client.post(reverse("absence_approve", args=[absence.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'id="absence-row-{absence.pk}"')
        self.assertIn("app:toast", response["HX-Trigger"])
        self.assertContains(response, 'id="pending-absences-badge-desktop"')
        self.assertContains(response, 'id="pending-absences-badge-mobile"')
        absence.refresh_from_db()
        self.assertEqual(absence.status, "APPROVED")

    def test_staff_absence_create_and_edit_roundtrip_saves_all_fields(self):
        self.client.force_login(self.leitung)
        create_data = {"employee": self.emp.pk, "absence_type": "SC", "start_date": "2026-10-12",
                       "end_date": "2026-10-14", "reason": "Fortbildung; Prüfung"}
        response = self.client.post(reverse("absence_create"), create_data)
        self.assertEqual(response.status_code, 302)
        absence = AbsenceRequest.objects.get(employee=self.emp)
        absence.refresh_from_db()
        self.assertEqual((absence.absence_type, absence.start_date, absence.end_date, absence.status, absence.reason),
                         ("SC", datetime.date(2026, 10, 12), datetime.date(2026, 10, 14), "APPROVED", "Fortbildung; Prüfung"))

        edit_data = {"employee": self.emp.pk, "absence_type": "U", "start_date": "2026-10-20",
                     "end_date": "2026-10-22", "status": "PENDING", "reason": "Urlaub aktualisiert"}
        response = self.client.post(reverse("absence_edit", args=[absence.pk]), edit_data)
        self.assertEqual(response.status_code, 302)
        absence.refresh_from_db()
        self.assertEqual((absence.absence_type, absence.start_date, absence.end_date, absence.status, absence.reason),
                         ("U", datetime.date(2026, 10, 20), datetime.date(2026, 10, 22), "PENDING", "Urlaub aktualisiert"))

    def test_staff_approve_reject_and_direct_school_syncs_to_roster(self):
        roster = MonthlyRoster.objects.create(year=2026, month=9, status="READY")
        ab = AbsenceRequest.objects.create(
            employee=self.emp,
            absence_type="U",
            start_date=datetime.date(2026, 9, 5),
            end_date=datetime.date(2026, 9, 6),
            status="PENDING",
            reason="Familienurlaub",
        )

        self.client.force_login(self.leitung)
        res_app = self.client.post(reverse("absence_approve", args=[ab.pk]))
        self.assertEqual(res_app.status_code, 302)
        ab.refresh_from_db()
        self.assertEqual(ab.status, "APPROVED")

        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 5)).slot1,
            "U",
        )
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 6)).slot1,
            "U",
        )

        # Ablehnen bereinigt den Eintrag wieder
        res_rej = self.client.post(reverse("absence_reject", args=[ab.pk]))
        self.assertEqual(res_rej.status_code, 302)
        ab.refresh_from_db()
        self.assertEqual(ab.status, "REJECTED")
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 5)).slot1,
            "F",
        )

        # Leitung trägt direkt Berufsschule (SC) über die Tabelle ein -> sofort APPROVED & im Dienstplan
        res_direct = self.client.post(reverse("absence_board"), {
            "employee": self.emp.pk,
            "absence_type": "SC",
            "start_date": "2026-09-21",
            "end_date": "2026-09-22",
            "reason": "Berufsschule Block",
        })
        self.assertEqual(res_direct.status_code, 302)
        sc = AbsenceRequest.objects.get(absence_type="SC")
        self.assertEqual(sc.status, "APPROVED")
        self.assertEqual(
            DailyShiftAssignment.objects.get(roster=roster, employee=self.emp, date=datetime.date(2026, 9, 21)).slot1,
            "SC",
        )


class SickLeaveAndReplacementTests(TestCase):
    def setUp(self):
        self.leitung = CustomUser.objects.create_user("leitung2@test.local", "password", is_staff=True)
        self.sick_user = CustomUser.objects.create_user("sick@test.local", "password")
        self.sick = EmployeeProfile.objects.create(user=self.sick_user, short_name="Krank", skills=["K"])
        self.day = datetime.date.today() + datetime.timedelta(days=2)
        self.roster = MonthlyRoster.objects.create(year=self.day.year, month=self.day.month, status="READY")
        self.shift = DailyShiftAssignment.objects.create(roster=self.roster, employee=self.sick, date=self.day, slot1="K", slot2="H", has_m=True)

    def test_housefather_can_report_sick_leave_for_an_employee(self):
        housefather = CustomUser.objects.create_user("leader@test.local", "password")
        EmployeeProfile.objects.create(user=housefather, short_name="Leitung", role_type="LEITUNG")
        self.client.force_login(housefather)

        response = self.client.get(reverse("sick_leave"))
        self.assertContains(response, "Mitarbeiter(in)")
        response = self.client.post(reverse("sick_leave"), {
            "employee": self.sick.pk,
            "start_date": self.day.isoformat(),
            "end_date": self.day.isoformat(),
            "reason": "Telefonische Krankmeldung",
        })
        self.assertEqual(response.status_code, 302)
        absence = AbsenceRequest.objects.get(absence_type="KR")
        self.assertEqual(absence.employee, self.sick)
        self.assertEqual(absence.status, "APPROVED")
        self.assertEqual(self.sick.shift_gaps.count(), 1)

    def test_staff_sick_leave_submission_is_already_acknowledged(self):
        from unittest.mock import patch

        EmployeeProfile.objects.create(user=self.leitung, short_name="Leitung", role_type="LEITUNG")
        self.client.force_login(self.leitung)

        with patch("apps.absences.views.notify_sick_leave_reported"):
            response = self.client.post(reverse("sick_leave"), {
                "employee": self.sick.pk,
                "start_date": self.day.isoformat(),
                "end_date": self.day.isoformat(),
                "reason": "Direkt gemeldet",
            })

        self.assertEqual(response.status_code, 302)
        absence = AbsenceRequest.objects.get(employee=self.sick, absence_type="KR")
        self.assertTrue(absence.acknowledged_by_staff)

    def test_sick_leave_roundtrip_saves_employee_dates_and_reason(self):
        self.client.force_login(self.sick_user)
        response = self.client.post(reverse("sick_leave"), {
            "start_date": self.day.isoformat(), "end_date": (self.day + datetime.timedelta(days=2)).isoformat(),
            "reason": "Arztbesuch; voraussichtlich bis Freitag",
        })
        self.assertEqual(response.status_code, 302)
        absence = AbsenceRequest.objects.get(employee=self.sick, absence_type="KR")
        absence.refresh_from_db()
        self.assertEqual((absence.start_date, absence.end_date), (self.day, self.day + datetime.timedelta(days=2)))
        self.assertEqual(absence.reason, "Arztbesuch; voraussichtlich bis Freitag")
        self.assertEqual(absence.status, "APPROVED")
        self.assertFalse(absence.acknowledged_by_staff)

    def test_past_sick_leave_is_rejected(self):
        self.client.force_login(self.sick_user)
        response = self.client.post(reverse("sick_leave"), {"start_date": (datetime.date.today() - datetime.timedelta(days=1)).isoformat(), "end_date": datetime.date.today().isoformat(), "reason": ""})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AbsenceRequest.objects.filter(absence_type="KR").exists())
        self.assertContains(response, "Startdatum darf nicht in der Vergangenheit liegen")

    def test_s_p_requires_only_s_skill(self):
        from apps.common.notifications import required_skills
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="S", missing_slot2="P")
        self.assertEqual(required_skills(gap), {"S"})

    def test_valid_sick_leave_redirects_and_lists_own_future_leave(self):
        self.client.force_login(self.sick_user)
        response = self.client.post(reverse("sick_leave"), {"start_date": self.day.isoformat(), "end_date": self.day.isoformat(), "reason": "Testnotiz"})
        self.assertRedirects(response, reverse("sick_leave"))
        response = self.client.get(reverse("sick_leave"))
        self.assertContains(response, "Testnotiz")
        self.assertContains(response, "Noch nicht von der Leitung zur Kenntnis genommen")

    def test_p_only_does_not_create_gap(self):
        self.shift.slot1, self.shift.slot2, self.shift.has_m = "P", "-", False
        self.shift.save()
        from apps.absences.views import register_sick_leave
        absence = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day)
        register_sick_leave(absence)
        self.assertFalse(OpenShiftGap.objects.filter(original_employee=self.sick, date=self.day).exists())

    def test_uncovered_gap_cleanup_closes_only_when_shift_is_covered(self):
        from unittest.mock import patch
        from apps.absences.services import cleanup_orphaned_open_gaps

        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=None, source_type="UNCOVERED", missing_slot1="K")
        with patch("apps.absences.services.ermittle_tages_bedarfe", return_value=({self.day.isoformat(): {"K": 1}}, {})), patch("apps.absences.services.compute_uncovered_for_day", return_value=["K"]):
            cleanup_orphaned_open_gaps(self.roster)
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_OPEN)
        with patch("apps.absences.services.ermittle_tages_bedarfe", return_value=({self.day.isoformat(): {"K": 1}}, {})), patch("apps.absences.services.compute_uncovered_for_day", return_value=[]):
            cleanup_orphaned_open_gaps(self.roster)
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)

    def test_gap_dismiss_closes_with_htmx(self):
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K")
        self.client.force_login(self.leitung)
        response = self.client.post(reverse("gap_dismiss", args=[gap.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("app:toast", response["HX-Trigger"])
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertIsNotNone(gap.closed_at)

    def test_uncovered_gap_dismiss_redirects_to_next_and_expires_pending_requests(self):
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=self.day, original_employee=None, source_type="UNCOVERED", missing_slot1="K",
        )
        request_item = ReplacementRequest.objects.create(gap=gap, employee=self.sick)
        next_url = reverse("monatsplan_ansicht", args=[self.roster.year, self.roster.month])
        self.client.force_login(self.leitung)

        response = self.client.post(reverse("gap_dismiss", args=[gap.pk]), {"next": next_url, "scope": "roster"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], next_url)
        gap.refresh_from_db()
        request_item.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual(request_item.status, ReplacementRequest.STATUS_EXPIRED)
        self.assertIsNotNone(request_item.responded_at)

    def test_htmx_uncovered_gap_dismiss_returns_toast_and_removes_last_gaps_section(self):
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=self.day, original_employee=None, source_type="UNCOVERED", missing_slot1="K",
        )
        request_item = ReplacementRequest.objects.create(gap=gap, employee=self.sick)
        next_url = reverse("monatsplan_ansicht", args=[self.roster.year, self.roster.month])
        self.client.force_login(self.leitung)

        response = self.client.post(
            reverse("gap_dismiss", args=[gap.pk]),
            {"next": next_url, "scope": "roster"},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response["HX-Trigger"])["app:toast"]["message"], "Anfrage abgebrochen.")
        self.assertContains(response, 'id="open-uncovered-gaps" hx-swap-oob="delete"', html=False)
        gap.refresh_from_db()
        request_item.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual(request_item.status, ReplacementRequest.STATUS_EXPIRED)

    def test_htmx_uncovered_gap_dismiss_keeps_section_when_other_gaps_remain(self):
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=self.day, original_employee=None, source_type="UNCOVERED", missing_slot1="K",
        )
        OpenShiftGap.objects.create(
            roster=self.roster, date=self.day + datetime.timedelta(days=1), original_employee=None,
            source_type="UNCOVERED", missing_slot1="H",
        )
        self.client.force_login(self.leitung)

        response = self.client.post(
            reverse("gap_dismiss", args=[gap.pk]),
            {"next": reverse("monatsplan_ansicht", args=[self.roster.year, self.roster.month]), "scope": "roster"},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")
        self.assertNotIn("hx-swap-oob", response.content.decode())

    def test_sick_report_saves_original_shift_before_marking_kr(self):
        from django.test import override_settings
        EmployeeProfile.objects.create(user=self.leitung, short_name="Leitung", role_type="LEITUNG")
        self.client.force_login(self.sick_user)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(reverse("sick_leave"), {"start_date": self.day.isoformat(), "end_date": self.day.isoformat(), "reason": ""})
        self.assertEqual(response.status_code, 302)
        absence = AbsenceRequest.objects.get()
        self.assertEqual(absence.status, "APPROVED")
        self.assertFalse(absence.acknowledged_by_staff)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.leitung.email])
        gap = self.sick.shift_gaps.get()
        self.assertEqual((gap.missing_slot1, gap.missing_slot2, gap.missing_m), ("K", "H", True))
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.slot1, "KR")

    def test_staff_sick_leave_list_defaults_to_current_and_filters_by_person(self):
        today = datetime.date.today()
        other = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("other@test.local", "password"), short_name="Andere")
        current = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", status="APPROVED", start_date=today, end_date=today, reason="Aktuell")
        old = AbsenceRequest.objects.create(employee=other, absence_type="KR", status="APPROVED", start_date=today - datetime.timedelta(days=3), end_date=today - datetime.timedelta(days=1), reason="Archiv")
        self.client.force_login(self.leitung)

        response = self.client.get(reverse("sick_leave"))
        self.assertContains(response, "Krankmeldungen")
        self.assertContains(response, current.reason)
        self.assertNotContains(response, old.reason)
        response = self.client.get(reverse("sick_leave"), {"current": "0", "person": other.pk})
        self.assertContains(response, old.reason)
        self.assertNotIn(current, response.context["sick_leaves"])

    def test_sick_leave_current_month_filter_shows_recently_ended_entries(self):
        from unittest.mock import patch

        today = datetime.date(2026, 12, 17)
        recent = AbsenceRequest.objects.create(
            employee=self.sick, absence_type="KR", status="APPROVED",
            start_date=datetime.date(2026, 12, 2), end_date=datetime.date(2026, 12, 9), reason="Diesen Monat",
        )
        older = AbsenceRequest.objects.create(
            employee=self.sick, absence_type="KR", status="APPROVED",
            start_date=datetime.date(2026, 11, 2), end_date=datetime.date(2026, 11, 9), reason="Vormonat",
        )
        self.client.force_login(self.leitung)

        with patch("django.utils.timezone.localdate", return_value=today):
            response = self.client.get(reverse("sick_leave"), {"current": "2"})

        self.assertIn(recent, response.context["sick_leaves"])
        self.assertNotIn(older, response.context["sick_leaves"])
        self.assertContains(response, "Aktueller Monat &amp; zukünftig")

    def test_manual_roster_absences_merge_and_split_and_kr_is_acknowledged(self):
        from apps.absences.services import sync_manual_absence_from_roster

        start = datetime.date(2026, 12, 2)
        for offset in range(8):
            sync_manual_absence_from_roster(self.sick, start + datetime.timedelta(days=offset), "U")

        absence = AbsenceRequest.objects.get(employee=self.sick, absence_type="U")
        self.assertEqual((absence.start_date, absence.end_date), (start, start + datetime.timedelta(days=7)))
        self.assertEqual(AbsenceRequest.objects.filter(employee=self.sick, absence_type="U").count(), 1)

        middle = start + datetime.timedelta(days=3)
        sync_manual_absence_from_roster(self.sick, middle, "F")
        periods = list(
            AbsenceRequest.objects.filter(employee=self.sick, absence_type="U")
            .order_by("start_date").values_list("start_date", "end_date")
        )
        self.assertEqual(periods, [(start, middle - datetime.timedelta(days=1)), (middle + datetime.timedelta(days=1), start + datetime.timedelta(days=7))])

        sync_manual_absence_from_roster(self.sick, middle, "KR")
        sick_leave = AbsenceRequest.objects.get(employee=self.sick, absence_type="KR")
        self.assertTrue(sick_leave.acknowledged_by_staff)

    def test_staff_can_acknowledge_and_cancel_sick_leave(self):
        absence = AbsenceRequest.objects.create(
            employee=self.sick, absence_type="KR", status="APPROVED",
            start_date=self.day, end_date=self.day,
        )
        OpenShiftGap.objects.create(
            roster=self.roster, date=self.day, original_employee=self.sick,
            missing_slot1="K", missing_slot2="-",
        )
        DailyShiftAssignment.objects.filter(pk=self.shift.pk).update(slot1="KR", slot2="-")
        self.client.force_login(self.leitung)

        response = self.client.post(reverse("sick_leave_acknowledge", args=[absence.pk]))
        self.assertEqual(response.status_code, 302)
        absence.refresh_from_db()
        self.assertTrue(absence.acknowledged_by_staff)

        response = self.client.post(reverse("sick_leave_cancel", args=[absence.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AbsenceRequest.objects.filter(pk=absence.pk).exists())
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.slot1, "K")
        self.assertEqual(self.shift.slot2, "-")
        self.assertEqual(self.sick.shift_gaps.get().status, OpenShiftGap.STATUS_CLOSED)

    def test_delete_kr_restores_original_and_closes_gap(self):
        absence = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day)
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="HR", missing_slot2="P", missing_m=True)
        self.shift.slot1, self.shift.slot2 = "KR", "-"
        self.shift.save()
        self.client.force_login(self.leitung)
        self.client.post(reverse("absence_delete", args=[absence.pk]))
        self.shift.refresh_from_db()
        gap.refresh_from_db()
        self.assertEqual((self.shift.slot1, self.shift.slot2, self.shift.has_m), ("HR", "P", True))
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)

    def test_editing_kr_date_closes_only_removed_gap(self):
        absence = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day + datetime.timedelta(days=1))
        removed = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="HR", missing_slot2="P")
        self.shift.slot1, self.shift.slot2 = "KR", "-"
        self.shift.save()
        self.client.force_login(self.leitung)
        from apps.absences.services import close_sick_leave_gaps, sync_absence_dates
        absence.start_date += datetime.timedelta(days=1)
        absence.end_date += datetime.timedelta(days=1)
        close_sick_leave_gaps(self.sick, [self.day])
        sync_absence_dates(absence, [self.day], force_remove=True)
        absence.save()
        removed.refresh_from_db()
        self.shift.refresh_from_db()
        self.assertEqual(removed.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual((self.shift.slot1, self.shift.slot2), ("HR", "P"))

    def test_reject_kr_closes_and_restores_open_gap(self):
        absence = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", status="APPROVED", start_date=self.day, end_date=self.day)
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="HR", missing_slot2="P")
        self.shift.slot1 = "KR"
        self.shift.save()
        self.client.force_login(self.leitung)
        self.client.post(reverse("absence_reject", args=[absence.pk]))
        gap.refresh_from_db()
        self.shift.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual((self.shift.slot1, self.shift.slot2), ("HR", "P"))

    def test_orphan_cleanup_closes_gap_and_expires_request(self):
        from apps.absences.services import cleanup_orphaned_open_gaps
        from .models import ReplacementRequest
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K")
        request = ReplacementRequest.objects.create(gap=gap, employee=self.sick)
        cleanup_orphaned_open_gaps(self.roster)
        gap.refresh_from_db()
        request.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual(request.status, ReplacementRequest.STATUS_EXPIRED)

    def test_wish_form_does_not_offer_sick_leave(self):
        self.client.force_login(self.sick_user)
        response = self.client.get(reverse("absence_board"))
        self.assertNotContains(response, 'value="KR"')

    def test_replacement_finder_excludes_minors_on_strict_holiday_and_afternoon_holidays_only(self):
        from apps.common.notifications import replacement_candidates

        minor = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("minor-replacement@test.local", "password"),
            short_name="Minderjährig", birth_date=datetime.date(2010, 1, 1), skills=["K", "FD"],
            max_days_month=31, max_consecutive_days=31,
        )
        for holiday in (datetime.date(2026, 1, 1), datetime.date(2026, 12, 25), datetime.date(2026, 5, 1), datetime.date(2026, 4, 5)):
            gap = OpenShiftGap.objects.create(roster=self.roster, date=holiday, original_employee=self.sick, missing_slot1="K")
            self.assertNotIn(minor, replacement_candidates(gap))
        afternoon_gap = OpenShiftGap.objects.create(
            roster=self.roster, date=datetime.date(2026, 12, 31), original_employee=self.sick,
            missing_slot1="K", missing_slot2="H",
        )
        self.assertNotIn(minor, replacement_candidates(afternoon_gap))
        morning_gap = OpenShiftGap.objects.create(
            roster=self.roster, date=datetime.date(2026, 12, 30), original_employee=self.sick,
            missing_slot1="FD", missing_slot2="-",
        )
        self.assertIn(minor, replacement_candidates(morning_gap))
        fd_gap = OpenShiftGap.objects.create(
            roster=self.roster, date=datetime.date(2026, 12, 31), original_employee=minor,
            missing_slot1="FD", missing_slot2="-",
        )
        self.assertNotIn(minor, replacement_candidates(fd_gap))
        another_minor = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("minor-fd-other@test.local", "password"),
            short_name="Minderjährig FD", birth_date=datetime.date(2010, 2, 1), skills=["FD"],
            max_days_month=31, max_consecutive_days=31,
        )
        self.assertIn(another_minor, replacement_candidates(fd_gap))

    def test_replacement_finder_requires_exact_skills_and_respects_five_day_rule(self):
        from apps.common.notifications import replacement_candidates
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K", missing_slot2="HR")
        partial = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("partial@test.local", "password"), short_name="Teil", skills=["K"])
        valid = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("valid@test.local", "password"), short_name="Okay", skills=["K", "HR"], max_consecutive_days=5)
        for offset in range(1, 6):
            d = self.day - datetime.timedelta(days=offset)
            previous_roster = MonthlyRoster.objects.get_or_create(year=d.year, month=d.month, defaults={"status": "READY"})[0]
            DailyShiftAssignment.objects.create(roster=previous_roster, employee=valid, date=d, slot1="K", slot2="-")
        ids = {employee.pk for employee in replacement_candidates(gap)}
        self.assertNotIn(partial.pk, ids)
        self.assertNotIn(valid.pk, ids)

    def test_school_assignment_counts_as_workday_in_replacement_finder(self):
        from apps.common.notifications import replacement_candidates

        candidate_day = datetime.date(2026, 10, 18)
        gap = OpenShiftGap.objects.create(
            roster=self.roster, date=candidate_day, original_employee=self.sick,
            missing_slot1="K", missing_slot2="-",
        )
        apprentice = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("apprentice@test.local", "password"),
            short_name="Azubi", role_type="AZUBI", skills=["K"], max_days_month=31, max_consecutive_days=7, allowed_weekdays=[0, 1, 2, 3, 4],
        )
        monday = candidate_day - datetime.timedelta(days=candidate_day.weekday())
        for offset in range(5):
            previous_day = monday + datetime.timedelta(days=offset)
            if previous_day == candidate_day:
                continue
            previous_roster = MonthlyRoster.objects.get_or_create(
                year=previous_day.year, month=previous_day.month, defaults={"status": "READY"}
            )[0]
            DailyShiftAssignment.objects.create(
                roster=previous_roster, employee=apprentice, date=previous_day,
                slot1="SC" if offset == 0 else "K", slot2="-",
            )

        candidates = replacement_candidates(gap)

        self.assertNotIn(apprentice, candidates)

    def test_htmx_sick_leave_and_replacement_actions_return_toasts(self):
        absence = AbsenceRequest.objects.create(employee=self.sick, absence_type="KR", start_date=self.day, end_date=self.day, status="APPROVED")
        self.client.force_login(self.leitung)
        response = self.client.post(reverse("sick_leave_acknowledge", args=[absence.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'id="sick-leave-card-{absence.pk}"')
        self.assertIn("app:toast", response["HX-Trigger"])

        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K")
        volunteer = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("htmx@test.local", "password"), short_name="HTMX", skills=["K"])
        request_item = ReplacementRequest.objects.create(gap=gap, employee=volunteer)
        self.client.force_login(volunteer.user)
        response = self.client.post(reverse("replacement_respond", args=[request_item.pk]), {"action": "decline"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("app:toast", response["HX-Trigger"])

    def test_first_volunteer_closes_gap_and_expires_other_requests(self):
        from django.test import override_settings
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K", missing_slot2="-")
        one = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("one@test.local", "password"), short_name="Eins", skills=["K"])
        two = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("two@test.local", "password"), short_name="Zwei", skills=["K"])
        r1 = ReplacementRequest.objects.create(gap=gap, employee=one)
        r2 = ReplacementRequest.objects.create(gap=gap, employee=two)
        self.client.force_login(one.user)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("replacement_respond", args=[r1.pk]), {"action": "accept"})
        self.assertEqual(response.status_code, 302)
        gap.refresh_from_db(); r1.refresh_from_db(); r2.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertEqual(r1.status, ReplacementRequest.STATUS_ACCEPTED)
        self.assertEqual(r2.status, ReplacementRequest.STATUS_EXPIRED)
        self.assertTrue(any("Hat sich erledigt" in message.subject for message in mail.outbox))
        assignment = DailyShiftAssignment.objects.get(roster=self.roster, employee=one, date=self.day)
        self.assertEqual(assignment.slot1, "K")
        self.assertTrue(assignment.is_manually_edited)

    def test_magic_link_get_is_read_only_and_post_accepts_without_login(self):
        from django.test import override_settings
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=None, source_type="UNCOVERED", missing_slot1="K")
        one = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("magic1@test.local", "password"), short_name="Magic1", skills=["K"])
        two = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("magic2@test.local", "password"), short_name="Magic2", skills=["K"])
        first = ReplacementRequest.objects.create(gap=gap, employee=one)
        other = ReplacementRequest.objects.create(gap=gap, employee=two)
        url = reverse("replacement_magic", args=[first.token])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ja, ich übernehme")
        first.refresh_from_db()
        self.assertEqual(first.status, ReplacementRequest.STATUS_PENDING)
        self.assertEqual(DailyShiftAssignment.objects.filter(roster=self.roster, date=self.day, employee=one).count(), 0)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"action": "accept"})
        self.assertEqual(response.status_code, 200)
        first.refresh_from_db(); other.refresh_from_db(); gap.refresh_from_db()
        self.assertEqual(first.status, ReplacementRequest.STATUS_ACCEPTED)
        self.assertEqual(other.status, ReplacementRequest.STATUS_EXPIRED)
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        self.assertTrue(DailyShiftAssignment.objects.filter(roster=self.roster, date=self.day, employee=one, slot1="K").exists())
        self.assertTrue(any("Hat sich erledigt" in message.subject for message in mail.outbox))

    def test_uncovered_request_route_creates_null_employee_gap_and_request(self):
        from unittest.mock import patch
        staff = self.leitung
        candidate = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("open-candidate@test.local", "password"), short_name="Open Candidate", role_type="ORT", skills=["K"])
        with patch("apps.absences.views.compute_uncovered_for_day", return_value=["K"]), patch("apps.absences.views.uncovered_candidates", return_value=[candidate]), patch("apps.absences.views.ermittle_tages_bedarfe", return_value=({self.day.isoformat(): {"K": 1}}, {})):
            self.client.force_login(staff)
            response = self.client.post(reverse("uncovered_request_create", args=[self.roster.year, self.roster.month]), {"date": self.day.isoformat(), "code": "K", "employees": [candidate.pk]})
        self.assertEqual(response.status_code, 302)
        gap = OpenShiftGap.objects.get(roster=self.roster, date=self.day, source_type="UNCOVERED")
        self.assertIsNone(gap.original_employee)
        self.assertTrue(ReplacementRequest.objects.filter(gap=gap, employee=candidate).exists())

    def test_replacement_finder_enforces_five_days_per_calendar_week(self):
        from apps.common.notifications import replacement_candidates

        today = datetime.date.today()
        monday = today - datetime.timedelta(days=today.weekday()) + datetime.timedelta(days=7)
        sunday = monday + datetime.timedelta(days=6)
        roster, _ = MonthlyRoster.objects.get_or_create(year=sunday.year, month=sunday.month, defaults={"status": "READY"})
        gap = OpenShiftGap.objects.create(roster=roster, date=sunday, original_employee=self.sick, missing_slot1="K", missing_slot2="-")
        five_day_worker = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("week5@test.local", "password"),
            short_name="Woche5",
            skills=["K"],
            max_consecutive_days=6,
        )
        four_day_worker = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("week4@test.local", "password"),
            short_name="Woche4",
            skills=["K"],
            max_consecutive_days=6,
        )
        # 5 Arbeitstage in derselben Woche mit Pause am Donnerstag -> nicht >5 am Stück, aber 5 in der Woche
        for offset in (0, 1, 2, 4, 5):
            DailyShiftAssignment.objects.create(
                roster=MonthlyRoster.objects.get_or_create(year=(monday + datetime.timedelta(days=offset)).year, month=(monday + datetime.timedelta(days=offset)).month, defaults={"status": "READY"})[0],
                employee=five_day_worker,
                date=monday + datetime.timedelta(days=offset),
                slot1="K",
                slot2="-",
            )
        # 4 Arbeitstage in derselben Woche -> darf am Sonntag noch einspringen
        for offset in (0, 1, 4, 5):
            DailyShiftAssignment.objects.create(
                roster=MonthlyRoster.objects.get_or_create(year=(monday + datetime.timedelta(days=offset)).year, month=(monday + datetime.timedelta(days=offset)).month, defaults={"status": "READY"})[0],
                employee=four_day_worker,
                date=monday + datetime.timedelta(days=offset),
                slot1="K",
                slot2="-",
            )

        ids = {employee.pk for employee in replacement_candidates(gap)}
        self.assertNotIn(five_day_worker.pk, ids)
        self.assertIn(four_day_worker.pk, ids)

    def test_staff_leitung_can_take_gap_directly_when_skilled(self):
        staff_profile = EmployeeProfile.objects.create(
            user=self.leitung,
            short_name="Leitung",
            role_type="LEITUNG",
            skills=["K", "H"],
            can_m=True,
        )
        gap = OpenShiftGap.objects.create(
            roster=self.roster,
            date=self.day,
            original_employee=self.sick,
            missing_slot1="K",
            missing_slot2="H",
            missing_m=True,
        )
        self.client.force_login(self.leitung)
        candidates_response = self.client.get(reverse("gap_candidates", args=[gap.pk]))
        self.assertContains(candidates_response, "Selbst übernehmen")

        response = self.client.post(reverse("gap_assign_direct", args=[gap.pk, staff_profile.pk]))
        self.assertEqual(response.status_code, 302)
        gap.refresh_from_db()
        self.assertEqual(gap.status, OpenShiftGap.STATUS_CLOSED)
        assignment = DailyShiftAssignment.objects.get(roster=self.roster, employee=staff_profile, date=self.day)
        self.assertEqual((assignment.slot1, assignment.slot2, assignment.has_m), ("K", "H", True))
        self.assertTrue(assignment.is_manually_edited)

    def test_gap_candidates_marks_already_requested_employees(self):
        gap = OpenShiftGap.objects.create(roster=self.roster, date=self.day, original_employee=self.sick, missing_slot1="K", missing_slot2="-")
        already = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("already@test.local", "password"), short_name="Bereits", skills=["K"])
        open_emp = EmployeeProfile.objects.create(user=CustomUser.objects.create_user("open@test.local", "password"), short_name="Offen", skills=["K"])
        ReplacementRequest.objects.create(gap=gap, employee=already)

        self.client.force_login(self.leitung)
        response = self.client.get(reverse("gap_candidates", args=[gap.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bereits")
        self.assertContains(response, "Angefragt")
        self.assertContains(response, f'value="{already.pk}" disabled', html=False)
        self.assertContains(response, f'value="{open_emp.pk}"', html=False)
        self.assertNotContains(response, f'value="{open_emp.pk}" disabled', html=False)

    def test_sick_leave_invalid_sort_falls_back_to_whitelisted_period(self):
        self.client.force_login(self.leitung)
        response = self.client.get(reverse("sick_leave"), {"current": "0", "sort": "employee__user__password", "dir": "bad"})
        self.assertEqual(response.context["sort_key"], "period")
        self.assertEqual(response.context["sort_dir"], "asc")

    def test_sick_leave_invalid_sort_falls_back_to_whitelisted_period(self):
        self.client.force_login(self.leitung)
        response = self.client.get(reverse("sick_leave"), {"current": "0", "sort": "employee__user__password", "dir": "bad"})
        self.assertEqual(response.context["sort_key"], "period")
        self.assertEqual(response.context["sort_dir"], "asc")
