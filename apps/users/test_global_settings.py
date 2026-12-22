from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.common.models import GlobalSettings
from apps.users.models import CustomUser, EmployeeProfile


class GlobalSettingsEmployeeDefaultsTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("defaults-staff@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=self.staff, short_name="Staff")

    def test_employee_create_uses_global_settings_defaults(self):
        settings_object = GlobalSettings.load()
        settings_object.default_weekly_hours = Decimal("37.50")
        settings_object.default_annual_vacation_days = 28
        settings_object.default_max_days_month = 19
        settings_object.default_max_consecutive_days = 4
        settings_object.save()
        self.client.force_login(self.staff)

        page = self.client.get(reverse("employee_create"))
        form = page.context["form"]
        self.assertEqual(Decimal(str(form["weekly_hours"].value())), Decimal("37.50"))
        self.assertEqual(form["annual_vacation_days"].value(), 28)
        self.assertEqual(form["max_days_month"].value(), 19)
        self.assertEqual(form["max_consecutive_days"].value(), 4)

        response = self.client.post(reverse("employee_create"), {
            "email": "settings-defaults@example.invalid", "short_name": "Defaults", "role_type": "FSJ",
        })

        self.assertEqual(response.status_code, 302)
        employee = EmployeeProfile.objects.get(user__email="settings-defaults@example.invalid")
        self.assertEqual(employee.weekly_hours, Decimal("37.50"))
        self.assertEqual(employee.annual_vacation_days, 28)
        self.assertEqual(employee.max_days_month, 19)
        self.assertEqual(employee.max_consecutive_days, 4)
        self.assertFalse(employee.simple_mode)