import datetime

from django.test import TestCase
from django.urls import reverse

from apps.common.models import SchoolHoliday
from apps.roster.models import MonthlyRoster
from apps.users.models import CustomUser, EmployeeProfile
from .models import OpenShiftGap


class SlotPreferenceCandidateHintTests(TestCase):
    day = datetime.date(2027, 7, 6)

    def setUp(self):
        self.staff = CustomUser.objects.create_user("hint-staff@test.local", "password", is_staff=True)
        EmployeeProfile.objects.create(user=self.staff, short_name="Staff", role_type="LEITUNG")
        self.original = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("hint-original@test.local", "password"),
            short_name="Original", skills=["K"],
        )
        self.candidate = EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user("hint-candidate@test.local", "password"),
            short_name="Kandidat", skills=["K"], max_days_month=31, max_consecutive_days=31,
        )
        self.candidate.slot_preferences.create(
            weekday=self.day.weekday(), part_of_day="AFTERNOON", reason="Kinderstunde",
        )
        self.roster = MonthlyRoster.objects.create(year=self.day.year, month=self.day.month, status="READY")
        self.gap = OpenShiftGap.objects.create(
            roster=self.roster, date=self.day, original_employee=self.original,
            missing_slot1="-", missing_slot2="K",
        )

    def test_soft_preference_candidate_stays_available_and_receives_hint(self):
        self.client.force_login(self.staff)

        response = self.client.get(reverse("gap_candidates", args=[self.gap.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kandidat")
        self.assertContains(response, "Hinweis: Kinderstunde")

    def test_pauseable_preference_hint_is_hidden_during_school_holidays(self):
        SchoolHoliday.objects.create(name="Sommerferien", start_date=self.day, end_date=self.day)
        self.client.force_login(self.staff)

        response = self.client.get(reverse("gap_candidates", args=[self.gap.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kandidat")
        self.assertNotContains(response, "Hinweis: Kinderstunde")