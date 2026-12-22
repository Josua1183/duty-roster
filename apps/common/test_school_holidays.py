from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.common.models import SchoolHoliday
from apps.users.models import CustomUser, EmployeeProfile


class SchoolHolidayTests(TestCase):
    def setUp(self):
        self.staff = CustomUser.objects.create_user("holiday-staff@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=self.staff, short_name="Staff")
        self.worker = CustomUser.objects.create_user("holiday-worker@test.local", "password")
        EmployeeProfile.objects.create(user=self.worker, short_name="Worker")
        self.url = reverse("global_settings")

    def test_is_holiday_includes_period_boundaries(self):
        SchoolHoliday.objects.create(
            name="Sommerferien 2027", start_date=date(2027, 7, 29), end_date=date(2027, 9, 11),
        )

        self.assertFalse(SchoolHoliday.is_holiday(date(2027, 7, 28)))
        self.assertTrue(SchoolHoliday.is_holiday(date(2027, 7, 29)))
        self.assertTrue(SchoolHoliday.is_holiday(date(2027, 9, 11)))
        self.assertFalse(SchoolHoliday.is_holiday(date(2027, 9, 12)))

    def test_staff_can_create_and_delete_holiday_from_global_settings(self):
        self.client.force_login(self.staff)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Schulferien (BW)")
        self.assertContains(page, 'type="date"')
        self.assertContains(page, 'name="holiday-start_date"')
        self.assertContains(page, 'name="holiday-end_date"')

        response = self.client.post(self.url, {
            "action": "add_school_holiday",
            "holiday-name": "Sommerferien 2027",
            "holiday-start_date": "2027-07-29",
            "holiday-end_date": "2027-09-11",
        }, follow=True)

        holiday = SchoolHoliday.objects.get(name="Sommerferien 2027")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Schulferien wurden angelegt.")
        self.assertContains(response, "Sommerferien 2027")

        response = self.client.post(self.url, {
            "action": "delete_school_holiday",
            "school_holiday_id": holiday.pk,
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Schulferien wurden gelöscht.")
        self.assertFalse(SchoolHoliday.objects.filter(pk=holiday.pk).exists())

    def test_invalid_holiday_range_is_rejected(self):
        self.client.force_login(self.staff)

        response = self.client.post(self.url, {
            "action": "add_school_holiday",
            "holiday-name": "Ungültig",
            "holiday-start_date": "2027-09-11",
            "holiday-end_date": "2027-07-29",
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(SchoolHoliday.objects.exists())
        self.assertContains(response, "Das Ende darf nicht vor dem Beginn liegen.")

    def test_non_staff_cannot_view_create_or_delete_holidays(self):
        holiday = SchoolHoliday.objects.create(
            name="Herbstferien 2027", start_date=date(2027, 10, 30), end_date=date(2027, 11, 6),
        )
        self.client.force_login(self.worker)

        page = self.client.get(self.url)
        create = self.client.post(self.url, {
            "action": "add_school_holiday",
            "holiday-name": "Unbefugt",
            "holiday-start_date": "2027-07-29",
            "holiday-end_date": "2027-09-11",
        })
        delete = self.client.post(self.url, {
            "action": "delete_school_holiday",
            "school_holiday_id": holiday.pk,
        })

        self.assertEqual(page.status_code, 302)
        self.assertEqual(create.status_code, 302)
        self.assertEqual(delete.status_code, 302)
        self.assertEqual(SchoolHoliday.objects.count(), 1)