import json

from django.test import TestCase
from django.urls import reverse

from apps.users.forms import EmployeeForm
from apps.users.models import CustomUser, EmployeeProfile


class RecurringSlotPreferenceFormTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("slot-staff@test.local", "password", is_staff=True)
        self.worker_user = CustomUser.objects.create_user("slot-worker@test.local", "password")
        self.employee = EmployeeProfile.objects.create(user=self.worker_user, short_name="Worker")

    def test_employee_form_saves_slot_preferences_and_renders_in_drawer(self):
        data = {
            "email": "slot-worker@test.local", "short_name": "Worker", "role_type": "FSJ",
            "skills": ["K"], "allowed_weekdays": ["0", "1"],
            "max_days_month": 22, "max_consecutive_days": 5,
            "slot_preferences": json.dumps([{
                "weekday": 1,
                "part_of_day": "AFTERNOON",
                "reason": "Kinderstunde",
                "pause_in_school_holidays": True,
            }]),
        }
        form = EmployeeForm(data=data, instance=self.employee, user_instance=self.worker_user)

        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        preference = self.employee.slot_preferences.get()
        self.assertEqual(preference.weekday, 1)
        self.assertEqual(preference.part_of_day, "AFTERNOON")
        self.assertEqual(preference.reason, "Kinderstunde")
        self.assertTrue(preference.pause_in_school_holidays)

        self.client.force_login(self.staff)
        response = self.client.get(reverse("employee_edit", args=[self.employee.pk]) + "?drawer=1", HTTP_HX_REQUEST="true")
        self.assertContains(response, "Regelmäßige Sperrwünsche (weich)")
        self.assertContains(response, "+ Termin hinzufügen")
        self.assertContains(response, 'name="slot_preferences"')
        self.assertContains(response, 'id="slot-preferences-initial"')
        self.assertContains(response, "Kinderstunde")

    def test_omitting_slot_preferences_keeps_existing_preferences(self):
        preference = self.employee.slot_preferences.create(
            weekday=1, part_of_day="AFTERNOON", reason="Kinderstunde",
        )
        form = EmployeeForm(
            data={
                "email": self.worker_user.email, "short_name": "Worker", "role_type": "FSJ",
                "max_days_month": 22, "max_consecutive_days": 5,
            },
            instance=self.employee,
            user_instance=self.worker_user,
        )

        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        self.assertTrue(self.employee.slot_preferences.filter(pk=preference.pk).exists())

    def test_invalid_slot_preferences_are_rejected(self):
        form = EmployeeForm(data={
            "email": self.worker_user.email, "short_name": "Worker", "role_type": "FSJ",
            "max_days_month": 22, "max_consecutive_days": 5,
            "slot_preferences": json.dumps([{
                "weekday": 7, "part_of_day": "AFTERNOON", "reason": "Kinderstunde",
                "pause_in_school_holidays": True,
            }]),
        }, instance=self.employee, user_instance=self.worker_user)

        self.assertFalse(form.is_valid())
        self.assertIn("slot_preferences", form.errors)