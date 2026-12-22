import datetime
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.common.models import SchoolHoliday
from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.users.models import CustomUser, EmployeeProfile


class RecurringSlotPreferenceSolverTests(TestCase):
    target_day = datetime.date(2027, 7, 6)

    def _employee(self, name):
        return EmployeeProfile.objects.create(
            user=CustomUser.objects.create_user(f"{name.lower().replace(' ', '-')}@solver.test", "password"),
            short_name=name,
            role_type="FSJ",
            skills=["K"],
            max_days_month=31,
            max_consecutive_days=31,
        )

    def _solve(self, require_afternoon=False):
        from apps.common.services.solver_service import berechne_monatsplan_in_db

        def demand(dates, _bookings):
            return (
                {day.isoformat(): ({"K": 1} if day == self.target_day else {}) for day in dates},
                {
                    day.isoformat(): ({"hat_gaeste_abends": True} if day == self.target_day and require_afternoon else {})
                    for day in dates
                },
            )

        with patch("apps.common.services.solver_engine.ermittle_tages_bedarfe", demand):
            ok, message = berechne_monatsplan_in_db(2027, 7, preserve_manual=False)
        self.assertTrue(ok, message)
        roster = MonthlyRoster.objects.get(year=2027, month=7)
        assignments = {
            assignment.employee.short_name: assignment
            for assignment in DailyShiftAssignment.objects.filter(roster=roster, date=self.target_day).select_related("employee")
        }
        return roster, assignments

    @override_settings(SOLVER_WORKERS=1)
    def test_other_fsj_covers_afternoon_on_a_normal_tuesday(self):
        preferred = self._employee("A Preferred")
        other = self._employee("B Other")
        preferred.slot_preferences.create(
            weekday=self.target_day.weekday(), part_of_day="AFTERNOON", reason="Kinderstunde",
        )

        _roster, assignments = self._solve()

        self.assertEqual(assignments[other.short_name].slot2, "K")
        self.assertNotEqual(assignments[preferred.short_name].slot2, "K")

    @override_settings(SOLVER_WORKERS=1)
    def test_preference_paused_in_school_holidays_has_same_plan_as_no_preference(self):
        preferred = self._employee("A Preferred")
        self._employee("B Other")
        preference = preferred.slot_preferences.create(
            weekday=self.target_day.weekday(), part_of_day="AFTERNOON", reason="Kinderstunde",
            pause_in_school_holidays=True,
        )
        SchoolHoliday.objects.create(
            name="Sommerferien", start_date=self.target_day, end_date=self.target_day,
        )

        _roster, holiday_assignments = self._solve()
        preference.delete()
        _roster, baseline_assignments = self._solve()

        self.assertEqual(
            {
                name: (assignment.slot1, assignment.slot2)
                for name, assignment in holiday_assignments.items()
            },
            {
                name: (assignment.slot1, assignment.slot2)
                for name, assignment in baseline_assignments.items()
            },
        )

    def test_only_available_employee_is_still_assigned_despite_soft_preference(self):
        employee = self._employee("Only Available")
        employee.slot_preferences.create(
            weekday=self.target_day.weekday(), part_of_day="AFTERNOON", reason="Notfall",
        )

        roster, assignments = self._solve(require_afternoon=True)

        assignment = assignments[employee.short_name]
        self.assertEqual((assignment.slot1, assignment.slot2), ("K", "K"))
        self.assertNotIn("1xK", roster.error_message)
        self.assertNotIn("1xK(Abend)", roster.error_message)