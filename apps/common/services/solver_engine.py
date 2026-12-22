import calendar
import datetime
import logging
import traceback
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Set, Tuple

from django.conf import settings
from django.db import connection, transaction
from ortools.sat.python import cp_model

from apps.absences.models import AbsenceRequest
from apps.bookings.models import Booking
from apps.common.models import GlobalSettings, SchoolHoliday
from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.users.models import EmployeeProfile
from .solver_constants import ALLOWED_COMBIS, FULL_TIME_ROLES, SCHEDULED_ROLES, TASKS, TASKS_SET
from .solver_demand import ermittle_tages_bedarfe, _normalize_task_for_model

logger = logging.getLogger(__name__)

REGULAR_CONTRACT_ROLES = FULL_TIME_ROLES | {"PART_TIME", "CHEF"}
RECURRING_SLOT_PREFERENCE_PENALTY = 120
SERVICE_DEMAND_SETTING_FIELDS = (
    "kitchen_thresholds", "double_service_guest_threshold", "housekeeping_thresholds",
    "office_enabled", "office_weekday", "laundry_enabled", "laundry_weekday",
    "house_round_enabled", "staff_breakfast_enabled",
)


def _solver_employees(queryset):
    return [employee for employee in queryset if employee.role_type != "ORT"]


def _employee_is_available_on(employee, day, global_start_date):
    if employee.employment_start_date is None and global_start_date and day < global_start_date:
        return False
    return employee.is_available_on(day)


def _service_demand_settings_are_default(settings_object):
    defaults = GlobalSettings()
    return all(
        getattr(settings_object, field) == getattr(defaults, field)
        for field in SERVICE_DEMAND_SETTING_FIELDS
    )


def _weekly_workday_goal(employee, week_start):
    effective_weekly_hours = sum(
        (employee.get_weekly_hours_on(week_start + timedelta(days=offset)) for offset in range(7)),
        Decimal("0"),
    ) / Decimal("7")
    if effective_weekly_hours <= 0:
        return 0
    if employee.only_half_day:
        return 5
    return min(5, int((effective_weekly_hours / Decimal("8")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


def _easter_sunday(year: int) -> datetime.date:
    a, b = year % 19, year // 100
    c = year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    value = h + l - 7 * m + 114
    return datetime.date(year, value // 31, value % 31 + 1)

def _berechne_monatsplan_in_db(year: int, month: int, preserve_manual: bool = True, cp_model_module=None) -> tuple[bool, str]:
    """
    Hauptfunktion: Liest alles aus Django aus, löst das Problem mit OR-Tools
    und speichert die fertigen Schichten in die Datenbank.
    """
    cp = cp_model_module or cp_model
    roster, _ = MonthlyRoster.objects.get_or_create(year=year, month=month)
    global_settings = GlobalSettings.load()
    global_start_date = global_settings.timekeeping_start_date

    manual_overrides: Dict[Tuple[int, datetime.date], Tuple[str, str, bool]] = {}
    if preserve_manual:
        manual_overrides = {
            (a.employee_id, a.date): (a.slot1, a.slot2, bool(a.has_m))
            for a in DailyShiftAssignment.objects.filter(roster=roster).select_related("employee")
            if a.employee.role_type != "ORT" and a.is_manually_edited
            and _employee_is_available_on(a.employee, a.date, global_start_date)
        }

    try:
        employees_qs = _solver_employees(
            EmployeeProfile.objects.filter(user__is_active=True).prefetch_related("slot_preferences").order_by("role_type", "short_name")
        )
        num_days = calendar.monthrange(year, month)[1]
        current_dates = [datetime.date(year, month, d) for d in range(1, num_days + 1)]
        current_dates_set = set(current_dates)
        month_start, month_end = current_dates[0].isoformat(), current_dates[-1].isoformat()
        employees_qs = [
            employee for employee in employees_qs
            if employee.role_type != "FERIE" or any(
                period["start"] <= month_end and period["end"] >= month_start
                for period in employee.availability_periods
            )
        ]
        school_holiday_ranges = SchoolHoliday.objects.filter(
            start_date__lte=current_dates[-1], end_date__gte=current_dates[0],
        )
        school_holiday_dates = {
            day for day in current_dates
            if any(holiday.start_date <= day <= holiday.end_date for holiday in school_holiday_ranges)
        }
        active_slot_preferences_by_employee_date = {}
        for employee in employees_qs:
            for preference in employee.slot_preferences.all():
                for day in current_dates:
                    if (
                        day.weekday() == preference.weekday
                        and (not preference.pause_in_school_holidays or day not in school_holiday_dates)
                    ):
                        active_slot_preferences_by_employee_date.setdefault((employee.id, day), set()).add(
                            preference.part_of_day
                        )
        active_employee_ids = {employee.id for employee in employees_qs}
        manual_overrides = {
            key: value for key, value in manual_overrides.items()
            if key[0] in active_employee_ids
        }
        if not employees_qs:
            roster.status = "FAILED"
            roster.error_message = "Keine aktiven Mitarbeiter mit Verfügbarkeit für diesen Monat gefunden!"
            roster.save()
            return False, roster.error_message

        # Vorlauftage (5 Tage des Vormonats)
        first_day = current_dates[0]
        history_dates = [first_day - timedelta(days=k) for k in range(5, 0, -1)]

        history_shifts = DailyShiftAssignment.objects.filter(date__in=history_dates).select_related("employee")
        worked_history: Dict[Tuple[int, str], bool] = {}
        for hs in history_shifts:
            hat_gearbeitet = any(task not in ("F", "U", "KR", "-") for task in (hs.slot1, hs.slot2))
            if _employee_is_available_on(hs.employee, hs.date, global_start_date):
                worked_history[(hs.employee_id, hs.date.strftime("%Y-%m-%d"))] = hat_gearbeitet

        # Buchungen & Abwesenheiten laden
        bookings = list(Booking.objects.filter(
            start_date__lte=current_dates[-1] + timedelta(days=2),
            end_date__gte=current_dates[0] - timedelta(days=3),
        ).select_related("group_profile"))

        approved_absences = list(AbsenceRequest.objects.filter(
            status="APPROVED",
            start_date__lte=current_dates[-1] + timedelta(days=5),
            end_date__gte=current_dates[0] - timedelta(days=5),
        ).select_related("employee"))

        if _service_demand_settings_are_default(global_settings):
            tages_bedarfe, day_info = ermittle_tages_bedarfe(current_dates, bookings)
        else:
            tages_bedarfe, day_info = ermittle_tages_bedarfe(current_dates, bookings, global_settings)

        # Hilfslisten
        azubi_names = [e.short_name for e in employees_qs if e.role_type == "AZUBI"]
        trainer_names = [
            e.short_name for e in employees_qs
            if "P_gruen" in e.skills and e.role_type not in ["AZUBI"]
        ]
        buero_names = [e.short_name for e in employees_qs if "B" in e.skills]

        w_azubis = [e.short_name for e in employees_qs if e.role_type == "AZUBI" and "W" in e.skills]
        w_fallback = [
            e.short_name for e in employees_qs
            if e.role_type != "AZUBI" and "W" in e.skills
        ]
        waesche_names = w_azubis + w_fallback

        # Normalisierte Lookup-Tabelle für manuelle Overrides
        normalized_manual: Dict[Tuple[int, datetime.date], Tuple[str, str, bool, bool]] = {}
        for (emp_id, d_val), (orig_s1, orig_s2, orig_hm) in manual_overrides.items():
            t1 = _normalize_task_for_model(orig_s1)
            t2 = _normalize_task_for_model(orig_s2)
            working = any(task not in ("-", "U", "KR") for task in (t1, t2))
            normalized_manual[(emp_id, d_val)] = (t1, t2, working, bool(orig_hm))

        # Lookup für Abwesenheiten im Monat
        fixed_absence_map: Dict[Tuple[int, datetime.date], str] = {}
        for ab in approved_absences:
            cur_ab = max(ab.start_date, current_dates[0])
            end_ab = min(ab.end_date, current_dates[-1])
            while cur_ab <= end_ab:
                fixed_absence_map.setdefault((ab.employee_id, cur_ab), ab.absence_type)
                cur_ab += timedelta(days=1)

        # -------------------------------------------------------------
        # 7. OR-TOOLS CP-SAT MODELL BAUEN
        # -------------------------------------------------------------
        model = cp.CpModel()
        ALL_TIMELINE_DATES = history_dates + current_dates

        x1 = {}
        x2 = {}
        is_working = {}
        m_task = {}
        has_fd = {}

        for emp in employees_qs:
            for d in history_dates:
                d_str = d.strftime("%Y-%m-%d")
                is_working[emp.short_name, d_str] = model.NewBoolVar(f"work_{emp.short_name}_{d_str}")
                hatte_arbeit = worked_history.get((emp.id, d_str), False)
                model.Add(is_working[emp.short_name, d_str] == (1 if hatte_arbeit else 0))

            for d in current_dates:
                d_str = d.strftime("%Y-%m-%d")
                is_working[emp.short_name, d_str] = model.NewBoolVar(f"work_{emp.short_name}_{d_str}")
                m_task[emp.short_name, d_str] = model.NewBoolVar(f"m_{emp.short_name}_{d_str}")
                has_fd[emp.short_name, d_str] = model.NewBoolVar(f"has_fd_{emp.short_name}_{d_str}")

                for task in TASKS:
                    x1[emp.short_name, d_str, task] = model.NewBoolVar(f"x1_{emp.short_name}_{d_str}_{task}")
                    x2[emp.short_name, d_str, task] = model.NewBoolVar(f"x2_{emp.short_name}_{d_str}_{task}")

                model.Add(sum(x1[emp.short_name, d_str, t] for t in TASKS) == 1)
                model.Add(sum(x2[emp.short_name, d_str, t] for t in TASKS) == 1)

                manual_norm = normalized_manual.get((emp.id, d))
                fixed_absence_for_day = fixed_absence_map.get((emp.id, d))

                if manual_norm is not None:
                    # Harte manuelle Tagesfixierung (inkl. "F" -> "-" sauber gemappt!)
                    t1, t2, working, hm_flag = manual_norm
                    for task in TASKS:
                        model.Add(x1[emp.short_name, d_str, task] == (1 if task == t1 else 0))
                        model.Add(x2[emp.short_name, d_str, task] == (1 if task == t2 else 0))
                    model.Add(is_working[emp.short_name, d_str] == (1 if working else 0))
                    model.Add(m_task[emp.short_name, d_str] == (1 if hm_flag else 0))
                elif fixed_absence_for_day:
                    typ = fixed_absence_for_day
                    task_symbol = "-" if typ in ["F", "-"] else typ
                    if task_symbol not in TASKS_SET:
                        task_symbol = "-"
                    model.Add(x1[emp.short_name, d_str, task_symbol] == 1)
                    model.Add(x2[emp.short_name, d_str, task_symbol] == 1)
                    if typ in ["U", "F", "KR", "-"]:
                        model.Add(is_working[emp.short_name, d_str] == 0)
                    elif typ == "SC":
                        model.Add(is_working[emp.short_name, d_str] == 1)
                else:
                    # Keine feste Abwesenheit und kein manueller Override
                    model.Add(x1[emp.short_name, d_str, "U"] == 0)
                    model.Add(x2[emp.short_name, d_str, "U"] == 0)
                    model.Add(x1[emp.short_name, d_str, "SC"] == 0)
                    model.Add(x2[emp.short_name, d_str, "SC"] == 0)
                    model.Add(x1[emp.short_name, d_str, "KR"] == 0)
                    model.Add(x2[emp.short_name, d_str, "KR"] == 0)
                    model.Add(x1[emp.short_name, d_str, "A"] == 0)
                    model.Add(x2[emp.short_name, d_str, "A"] == 0)

                    # Frei-Bedingungen
                    model.Add(x1[emp.short_name, d_str, "-"] == 1).OnlyEnforceIf(is_working[emp.short_name, d_str].Not())
                    model.Add(x2[emp.short_name, d_str, "-"] == 1).OnlyEnforceIf(is_working[emp.short_name, d_str].Not())
                    model.Add(x1[emp.short_name, d_str, "-"] == 0).OnlyEnforceIf(is_working[emp.short_name, d_str])

                    # JArbSchG § 18: Minderjährige an Heiligabend/Silvester nur bis 14 Uhr.
                    minor_half_day = emp.is_minor_on(d) and (d.month, d.day) in {(12, 24), (12, 31)}
                    if minor_half_day:
                        model.Add(x2[emp.short_name, d_str, "-"] == 1)

                    # Vollzeitkräfte und CHEF (80%) haben nachmittags nicht frei, wenn sie arbeiten (außer bei KL/-).
                    # Die gesetzliche Halbtagsregel für Minderjährige hat hier Vorrang.
                    if (
                        emp.role_type in FULL_TIME_ROLES | {"CHEF"}
                        and not minor_half_day
                        and "AFTERNOON" not in active_slot_preferences_by_employee_date.get((emp.id, d), set())
                    ):
                        model.Add(x2[emp.short_name, d_str, "-"] == 0).OnlyEnforceIf([
                            is_working[emp.short_name, d_str],
                            x1[emp.short_name, d_str, "KL"].Not(),
                        ])

                    # Nur Halbtags
                    if emp.only_half_day:
                        model.Add(x2[emp.short_name, d_str, "-"] == 1)

                    # Skills prüfen
                    for task in TASKS:
                        if task not in ["-", "U", "SC", "KR"] and task not in emp.skills:
                            model.Add(x1[emp.short_name, d_str, task] == 0)
                            model.Add(x2[emp.short_name, d_str, task] == 0)

                if (
                    emp.role_type in REGULAR_CONTRACT_ROLES
                    and emp.get_weekly_hours_on(d) <= 0
                    and manual_norm is None
                ):
                    model.Add(is_working[emp.short_name, d_str] == 0)

                # JArbSchG § 18: Beschäftigungsverbot an strengen Feiertagen.
                strict_minor_holiday = (
                    (d.month, d.day) in {(12, 25), (1, 1), (5, 1)}
                    or d == _easter_sunday(d.year)
                )
                if (
                    emp.is_minor_on(d) and strict_minor_holiday
                    and (emp.id, d) not in normalized_manual
                ):
                    model.Add(is_working[emp.short_name, d_str] == 0)

                # Erlaubte Wochentage
                if d.weekday() not in emp.allowed_weekdays:
                    model.Add(is_working[emp.short_name, d_str] == 0)

                # Rigide Aufgaben (ganztags), außer KL an reinen Abreisetagen
                for rigid_task in ["KL", "HL", "B", "SC", "U", "KR"]:
                    if rigid_task != "KL" or not day_info.get(d_str, {}).get("kl_halb", False):
                        model.Add(x1[emp.short_name, d_str, rigid_task] == x2[emp.short_name, d_str, rigid_task])

                # ALLOWED_COMBIS
                manual_external_work = manual_norm is not None and "A" in manual_norm[:2]
                if not emp.only_half_day and not manual_external_work:
                    for t1 in TASKS:
                        for t2 in TASKS:
                            if t1 not in ["-", "U", "KR"] and t2 not in ["-", "U", "KR"] and t1 != t2:
                                if (t1, t2) not in ALLOWED_COMBIS:
                                    model.Add(x1[emp.short_name, d_str, t1] + x2[emp.short_name, d_str, t2] <= 1)

                # has_fd Hilfsvariable
                model.Add(x1[emp.short_name, d_str, "FD"] + x2[emp.short_name, d_str, "FD"] >= 1).OnlyEnforceIf(
                    has_fd[emp.short_name, d_str]
                )
                model.Add(x1[emp.short_name, d_str, "FD"] + x2[emp.short_name, d_str, "FD"] == 0).OnlyEnforceIf(
                    has_fd[emp.short_name, d_str].Not()
                )

                # Harte Verfügbarkeitsregel auch bei manuellen Overrides und festen Abwesenheiten.
                if not _employee_is_available_on(emp, d, global_start_date):
                    model.Add(is_working[emp.short_name, d_str] == 0)

                # M-Regeln nur für automatisch geplante Zellen erzwingen
                if manual_norm is None:
                    model.Add(m_task[emp.short_name, d_str] + has_fd[emp.short_name, d_str] <= 1)
                    model.Add(m_task[emp.short_name, d_str] <= is_working[emp.short_name, d_str])
                    if not emp.can_m:
                        model.Add(m_task[emp.short_name, d_str] == 0)

        # -------------------------------------------------------------
        # 8. SC-Puffer: Tag vor/nach Berufsschule/Seminar (>=5 Tage) frei
        # -------------------------------------------------------------
        sc_days_by_emp: Dict[int, Set[str]] = {e.id: set() for e in employees_qs}
        for ab in approved_absences:
            if ab.absence_type == "SC" and ab.employee_id in sc_days_by_emp:
                cur_sc = max(ab.start_date, current_dates[0])
                end_sc = min(ab.end_date, current_dates[-1])
                while cur_sc <= end_sc:
                    sc_days_by_emp[ab.employee_id].add(cur_sc.strftime("%Y-%m-%d"))
                    cur_sc += timedelta(days=1)

        sc_hard_free: Dict[int, Set[str]] = {e.id: set() for e in employees_qs}
        sc_soft_free: Set[Tuple[str, str]] = set()
        for ab in approved_absences:
            if ab.absence_type == "SC" and ab.employee_id in sc_hard_free:
                block_len = (ab.end_date - ab.start_date).days + 1
                if block_len >= 5:
                    emp_name = ab.employee.short_name
                    for bound_date in [ab.start_date - timedelta(days=1), ab.end_date + timedelta(days=1)]:
                        if bound_date in current_dates_set:
                            b_str = bound_date.strftime("%Y-%m-%d")
                            if (
                                (emp_name, b_str) in is_working
                                and b_str not in sc_days_by_emp[ab.employee_id]
                                and (ab.employee_id, bound_date) not in normalized_manual
                            ):
                                model.Add(is_working[emp_name, b_str] == 0)
                                sc_hard_free[ab.employee_id].add(b_str)
                    for soft_date in [ab.start_date - timedelta(days=2), ab.end_date + timedelta(days=2)]:
                        if soft_date in current_dates_set:
                            s_str = soft_date.strftime("%Y-%m-%d")
                            if (
                                (emp_name, s_str) in is_working
                                and s_str not in sc_days_by_emp[ab.employee_id]
                                and (ab.employee_id, soft_date) not in normalized_manual
                            ):
                                sc_soft_free.add((emp_name, s_str))

        # -------------------------------------------------------------
        # 9. DIE 5-TAGE-REGEL (inkl. Vorlauf & manuelle Arbeitstage)
        # -------------------------------------------------------------
        for emp in employees_qs:
            limit = emp.max_consecutive_days
            fixed_work_days = {
                d_val.strftime("%Y-%m-%d")
                for (emp_id, d_val), (_t1, _t2, working, _hm) in normalized_manual.items()
                if emp_id == emp.id and working
            }
            for hd in history_dates:
                hd_str = hd.strftime("%Y-%m-%d")
                if worked_history.get((emp.id, hd_str), False):
                    fixed_work_days.add(hd_str)

            for i in range(len(ALL_TIMELINE_DATES) - limit):
                window = [ALL_TIMELINE_DATES[i + k].strftime("%Y-%m-%d") for k in range(limit + 1)]
                fixed_in_window = sum(tag_str in fixed_work_days for tag_str in window)
                model.Add(sum(is_working[emp.short_name, tag_str] for tag_str in window) <= max(limit, fixed_in_window))

        # -------------------------------------------------------------
        # 10. P_gruen (Projekt Grün) — Azubi-Tag mit Trainer (auch halbtags!)
        # -------------------------------------------------------------
        azubi_ids = {e.id for e in employees_qs if e.role_type == "AZUBI"}
        trainer_ids = {
            e.id for e in employees_qs
            if "P_gruen" in e.skills and e.role_type not in ["AZUBI"]
        }

        for d in current_dates:
            d_str = d.strftime("%Y-%m-%d")
            for slot, x_slot in [(1, x1), (2, x2)]:
                manual_pg_tr = sum(
                    1 for e in employees_qs
                    if e.id in trainer_ids and (e.id, d) in normalized_manual
                    and normalized_manual[(e.id, d)][slot - 1] == "P_gruen"
                )
                manual_pg_az = sum(
                    1 for e in employees_qs
                    if e.id in azubi_ids and (e.id, d) in normalized_manual
                    and normalized_manual[(e.id, d)][slot - 1] == "P_gruen"
                )
                # Falls manuell keine asymmetrische P_gruen-Zuweisung vorliegt, Paarung erzwingen
                if manual_pg_tr == manual_pg_az and manual_pg_az <= 1:
                    model.Add(
                        sum(x_slot[tr, d_str, "P_gruen"] for tr in trainer_names)
                        == sum(x_slot[az, d_str, "P_gruen"] for az in azubi_names)
                    )
                    model.Add(sum(x_slot[az, d_str, "P_gruen"] for az in azubi_names) <= 1)

        has_pg_day = {}
        if trainer_names and azubi_names:
            for e in employees_qs:
                if e.role_type == "AZUBI":
                    az = e.short_name
                    manual_pg_count = sum(
                        1 for d_val in current_dates
                        if (e.id, d_val) in normalized_manual
                        and "P_gruen" in normalized_manual[(e.id, d_val)][:2]
                    )
                    for d in current_dates:
                        d_str = d.strftime("%Y-%m-%d")
                        pg_d = model.NewBoolVar(f"pg_day_{az}_{d_str}")
                        model.Add(pg_d >= x1[az, d_str, "P_gruen"])
                        model.Add(pg_d >= x2[az, d_str, "P_gruen"])
                        model.Add(pg_d <= x1[az, d_str, "P_gruen"] + x2[az, d_str, "P_gruen"])
                        has_pg_day[(az, d_str)] = pg_d
                    model.Add(
                        sum(has_pg_day[(az, d.strftime("%Y-%m-%d"))] for d in current_dates)
                        <= max(1, manual_pg_count)
                    )

        # -------------------------------------------------------------
        # 11. TAGESBEDARFE DECKEN (manuelle Overrides dürfen Bedarf nicht infeasible machen!)
        # -------------------------------------------------------------
        uncovered_KL = {}
        uncovered_FD = {}
        uncovered_S = {}
        uncovered_HL = {}
        uncovered_M = {}
        uncovered_HR = {}
        uncovered_K = {}
        uncovered_K_abend = {}
        uncovered_H = {}

        def _manual_count(d_val: datetime.date, task_name: str, slot_idx: int) -> int:
            return sum(
                1 for e in employees_qs
                if (e.id, d_val) in normalized_manual
                and normalized_manual[(e.id, d_val)][slot_idx] == task_name
            )

        for d in current_dates:
            d_str = d.strftime("%Y-%m-%d")
            bedarf = tages_bedarfe.get(d_str, {})
            info = day_info.get(d_str, {})

            # 1. Mitarbeiterfrühstück (M)
            manual_m_cnt = sum(
                1 for e in employees_qs
                if (e.id, d) in normalized_manual and normalized_manual[(e.id, d)][2]
            )
            if "M" in bedarf:
                if manual_m_cnt >= 1:
                    uncovered_M[d_str] = model.NewConstant(0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(m_task[e.short_name, d_str] == 0)
                else:
                    uncovered_M[d_str] = model.NewBoolVar(f"uncovered_M_{d_str}")
                    model.Add(
                        sum(m_task[e.short_name, d_str] for e in employees_qs if e.can_m)
                        + uncovered_M[d_str] == 1
                    )
            else:
                uncovered_M[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(m_task[e.short_name, d_str] == 0)

            # 2. Küchenleitung (KL)
            man_kl1 = _manual_count(d, "KL", 0)
            man_kl2 = _manual_count(d, "KL", 1)
            if "KL" in bedarf:
                uncovered_KL[d_str] = model.NewBoolVar(f"uncovered_KL_{d_str}")
                if max(man_kl1, man_kl2) >= 1:
                    model.Add(uncovered_KL[d_str] == 0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x1[e.short_name, d_str, "KL"] == 0)
                            model.Add(x2[e.short_name, d_str, "KL"] == 0)
                else:
                    model.Add(sum(x1[e.short_name, d_str, "KL"] for e in employees_qs) + uncovered_KL[d_str] == 1)
                    model.Add(sum(x2[e.short_name, d_str, "KL"] for e in employees_qs) + uncovered_KL[d_str] == 1)
            elif "KL/-" in bedarf:
                uncovered_KL[d_str] = model.NewBoolVar(f"uncovered_KL_{d_str}")
                if info.get("reine_fr_abreise", False):
                    model.Add(uncovered_KL[d_str] == 0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x1[e.short_name, d_str, "KL"] == 0)
                            model.Add(x2[e.short_name, d_str, "KL"] == 0)
                elif man_kl1 >= 1:
                    model.Add(uncovered_KL[d_str] == 0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x1[e.short_name, d_str, "KL"] == 0)
                            model.Add(x2[e.short_name, d_str, "KL"] == 0)
                else:
                    model.Add(sum(x1[e.short_name, d_str, "KL"] for e in employees_qs) + uncovered_KL[d_str] == 1)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x2[e.short_name, d_str, "KL"] == 0)
            else:
                uncovered_KL[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "KL"] == 0)
                        model.Add(x2[e.short_name, d_str, "KL"] == 0)

            # 3. Küche (K)
            k_count = bedarf.get("K", 0) + bedarf.get("K_intern", 0)
            man_k1 = _manual_count(d, "K", 0)
            man_k2 = _manual_count(d, "K", 1)
            if k_count > 0:
                target_k1 = max(k_count, man_k1)
                uncovered_K[d_str] = model.NewIntVar(0, target_k1, f"uncovered_K_{d_str}")
                model.Add(
                    sum(x1[e.short_name, d_str, "K"] for e in employees_qs) + uncovered_K[d_str] == target_k1
                )
                if info.get("hat_gaeste_abends", False):
                    target_k2 = max(k_count, man_k2)
                    uncovered_K_abend[d_str] = model.NewIntVar(0, target_k2, f"uncovered_K_abend_{d_str}")
                    model.Add(
                        sum(x2[e.short_name, d_str, "K"] for e in employees_qs) + uncovered_K_abend[d_str] == target_k2
                    )
                elif info.get("k_vormittag_only", False):
                    uncovered_K_abend[d_str] = model.NewConstant(0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x2[e.short_name, d_str, "K"] == 0)
                else:
                    uncovered_K_abend[d_str] = model.NewConstant(0)
                    model.Add(sum(x2[e.short_name, d_str, "K"] for e in employees_qs) <= max(k_count, man_k2))
            else:
                uncovered_K[d_str] = model.NewConstant(0)
                uncovered_K_abend[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "K"] == 0)
                        model.Add(x2[e.short_name, d_str, "K"] == 0)

            # 4. Frühdienst (FD) — nutzt jetzt 1 oder 2 aus bedarf!
            man_fd1 = _manual_count(d, "FD", 0)
            man_fd2 = _manual_count(d, "FD", 1)
            if "FD_ganztag" in bedarf:
                fd_soll = max(bedarf["FD_ganztag"], man_fd1, man_fd2)
                uncovered_FD[d_str] = model.NewIntVar(0, fd_soll, f"uncovered_FD_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "FD"] for e in employees_qs) + uncovered_FD[d_str] == fd_soll)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "FD"] == x2[e.short_name, d_str, "FD"])
                if man_fd1 != man_fd2:
                    # Falls manuell halbtags FD eingetragen wurde, Nachmittagssumme absichern
                    model.Add(sum(x2[e.short_name, d_str, "FD"] for e in employees_qs) + uncovered_FD[d_str] >= fd_soll)
            elif "FD_anreise" in bedarf:
                fd_soll = max(bedarf["FD_anreise"], man_fd2)
                uncovered_FD[d_str] = model.NewIntVar(0, fd_soll, f"uncovered_FD_{d_str}")
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "FD"] == 0)
                model.Add(sum(x2[e.short_name, d_str, "FD"] for e in employees_qs) + uncovered_FD[d_str] == fd_soll)
            elif "FD_abreise" in bedarf:
                fd_soll = max(bedarf["FD_abreise"], man_fd1)
                uncovered_FD[d_str] = model.NewIntVar(0, fd_soll, f"uncovered_FD_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "FD"] for e in employees_qs) + uncovered_FD[d_str] == fd_soll)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x2[e.short_name, d_str, "FD"] == 0)
            else:
                uncovered_FD[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "FD"] == 0)
                        model.Add(x2[e.short_name, d_str, "FD"] == 0)

            # 5. Spüler (S)
            man_s1 = _manual_count(d, "S", 0)
            man_s2 = _manual_count(d, "S", 1)
            if "S" in bedarf:
                s_soll = max(bedarf.get("S", 1), man_s1, man_s2)
                uncovered_S[d_str] = model.NewIntVar(0, s_soll, f"uncovered_S_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "S"] for e in employees_qs) + uncovered_S[d_str] == s_soll)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "S"] == x2[e.short_name, d_str, "S"])
                if info.get("s_vormittag_only", False):
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x2[e.short_name, d_str, "S"] == 0)
                if info.get("s_abend_only", False):
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x1[e.short_name, d_str, "S"] == 0)
            elif "S_halb" in bedarf:
                # Tagesbedarf ist für diese Schicht bereits gekappt; Overrides bleiben explizit erhalten.
                s_soll = max(bedarf.get("S_halb", 1), man_s1)
                uncovered_S[d_str] = model.NewIntVar(0, s_soll, f"uncovered_S_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "S"] for e in employees_qs) + uncovered_S[d_str] == s_soll)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x2[e.short_name, d_str, "S"] == 0)
            elif "S_abend" in bedarf:
                s_soll = max(bedarf.get("S_abend", 1), man_s2)
                uncovered_S[d_str] = model.NewIntVar(0, s_soll, f"uncovered_S_{d_str}")
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "S"] == 0)
                model.Add(sum(x2[e.short_name, d_str, "S"] for e in employees_qs) + uncovered_S[d_str] == s_soll)
            elif "S_halb_flex" in bedarf:
                s_soll = max(1, man_s1 + man_s2)
                uncovered_S[d_str] = model.NewIntVar(0, s_soll, f"uncovered_S_{d_str}")
                model.Add(
                    sum(x1[e.short_name, d_str, "S"] + x2[e.short_name, d_str, "S"] for e in employees_qs)
                    + uncovered_S[d_str] == s_soll
                )
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "S"] + x2[e.short_name, d_str, "S"] <= 1)
            else:
                uncovered_S[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "S"] == 0)
                        model.Add(x2[e.short_name, d_str, "S"] == 0)

            # 6. Hausrunde (HR)
            man_hr1 = _manual_count(d, "HR", 0)
            if "Hausrunde" in bedarf:
                hr_soll = max(1, man_hr1)
                uncovered_HR[d_str] = model.NewIntVar(0, hr_soll, f"uncovered_HR_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "HR"] for e in employees_qs) + uncovered_HR[d_str] == hr_soll)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x2[e.short_name, d_str, "HR"] == 0)
            else:
                uncovered_HR[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "HR"] == 0)
                        model.Add(x2[e.short_name, d_str, "HR"] == 0)

            # 7. Hausputz (H)
            man_h1 = _manual_count(d, "H", 0)
            man_h2 = _manual_count(d, "H", 1)
            if "H" in bedarf:
                h_soll = max(bedarf.get("H", 2), man_h1)
                uncovered_H[d_str] = model.NewIntVar(0, h_soll, f"uncovered_H_{d_str}")
                model.Add(sum(x1[e.short_name, d_str, "H"] for e in employees_qs) + uncovered_H[d_str] == h_soll)
                model.Add(sum(x2[e.short_name, d_str, "H"] for e in employees_qs) <= max(man_h2, h_soll - man_h1))
            else:
                uncovered_H[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "H"] == 0)
                        model.Add(x2[e.short_name, d_str, "H"] == 0)

            # 8. Hausputzleitung (HL)
            man_hl1 = _manual_count(d, "HL", 0)
            man_hl2 = _manual_count(d, "HL", 1)
            if "HL" in bedarf:
                uncovered_HL[d_str] = model.NewBoolVar(f"uncovered_HL_{d_str}")
                if max(man_hl1, man_hl2) >= 1:
                    model.Add(uncovered_HL[d_str] == 0)
                    for e in employees_qs:
                        if (e.id, d) not in normalized_manual:
                            model.Add(x1[e.short_name, d_str, "HL"] == 0)
                            model.Add(x2[e.short_name, d_str, "HL"] == 0)
                else:
                    model.Add(sum(x1[e.short_name, d_str, "HL"] for e in employees_qs) + uncovered_HL[d_str] == 1)
                    model.Add(sum(x2[e.short_name, d_str, "HL"] for e in employees_qs) + uncovered_HL[d_str] == 1)
            else:
                uncovered_HL[d_str] = model.NewConstant(0)
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "HL"] == 0)
                        model.Add(x2[e.short_name, d_str, "HL"] == 0)

        # -------------------------------------------------------------
        # 11b. BÜRO (B): Dienstags (+/- 1 Tag) + 1 Azubi-Bürotag/Monat (manuell-sicher!)
        # -------------------------------------------------------------
        tuesday_dates = [d for d in current_dates if d.weekday() == 1]
        uncovered_B_tue = {}
        uncovered_B_azubi = model.NewConstant(0)
        b_shift_penalties = []
        b_consec_penalties = []

        for d in current_dates:
            d_str = d.strftime("%Y-%m-%d")
            for e in employees_qs:
                if e.short_name not in buero_names and (e.id, d) not in normalized_manual:
                    model.Add(x1[e.short_name, d_str, "B"] == 0)
                    model.Add(x2[e.short_name, d_str, "B"] == 0)

        manual_b_days = {
            d_val for d_val in current_dates
            if any(
                (e.id, d_val) in normalized_manual and "B" in normalized_manual[(e.id, d_val)][:2]
                for e in employees_qs
            )
        }

        if buero_names:
            b_auto_on_day = {}
            b_any_on_day = {}
            for d in current_dates:
                d_str = d.strftime("%Y-%m-%d")
                b_auto_on_day[d_str] = model.NewBoolVar(f"b_auto_{d_str}")
                auto_b_emps = [e.short_name for e in employees_qs if e.short_name in buero_names and (e.id, d) not in normalized_manual]
                if auto_b_emps:
                    model.Add(sum(x1[b, d_str, "B"] for b in auto_b_emps) == b_auto_on_day[d_str])
                else:
                    model.Add(b_auto_on_day[d_str] == 0)

                if d in manual_b_days:
                    b_any_on_day[d_str] = model.NewConstant(1)
                else:
                    b_any_on_day[d_str] = b_auto_on_day[d_str]

            b_order = {}
            covered_tue_by_manual = set()
            for t_date in tuesday_dates:
                t_str = t_date.strftime("%Y-%m-%d")
                win = [wd for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)] if wd in current_dates_set]
                if any(wd in manual_b_days for wd in win):
                    uncovered_B_tue[t_str] = model.NewConstant(0)
                    covered_tue_by_manual.add(t_str)
                else:
                    uncovered_B_tue[t_str] = model.NewBoolVar(f"uncovered_B_tue_{t_str}")
                    for wd in win:
                        wd_str = wd.strftime("%Y-%m-%d")
                        b_order[(t_str, wd_str)] = model.NewBoolVar(f"b_ord_{t_str}_{wd_str}")
                        if wd != t_date:
                            b_shift_penalties.append(b_order[(t_str, wd_str)] * 40)
                    model.Add(sum(b_order[(t_str, wd.strftime("%Y-%m-%d"))] for wd in win) + uncovered_B_tue[t_str] == 1)

            b_window_dates = {
                wd for t_date in tuesday_dates
                for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)]
                if wd in current_dates_set
            }
            has_manual_extra_b = any(d_val not in b_window_dates for d_val in manual_b_days)

            b_azubi = {}
            if azubi_names and not has_manual_extra_b:
                uncovered_B_azubi = model.NewBoolVar("uncovered_B_azubi")
                for d in current_dates:
                    d_str = d.strftime("%Y-%m-%d")
                    b_azubi[d_str] = model.NewBoolVar(f"b_azubi_{d_str}")
                model.Add(sum(b_azubi[d.strftime("%Y-%m-%d")] for d in current_dates) + uncovered_B_azubi == 1)

            for d in current_dates:
                d_str = d.strftime("%Y-%m-%d")
                sources = [b_order[(t.strftime("%Y-%m-%d"), d_str)] for t in tuesday_dates if (t.strftime("%Y-%m-%d"), d_str) in b_order]
                if d_str in b_azubi:
                    sources.append(b_azubi[d_str])
                if sources:
                    model.Add(sum(sources) == b_auto_on_day[d_str])
                else:
                    model.Add(b_auto_on_day[d_str] == 0)

            # Zwei B-Tage direkt hintereinander vermeiden (weiche Strafe, z.B. 29.+30.09.)
            for i in range(len(current_dates) - 1):
                d1_str = current_dates[i].strftime("%Y-%m-%d")
                d2_str = current_dates[i + 1].strftime("%Y-%m-%d")
                both_b = model.NewBoolVar(f"both_b_{d1_str}")
                model.Add(both_b >= b_any_on_day[d1_str] + b_any_on_day[d2_str] - 1)
                b_consec_penalties.append(both_b * 20)
        else:
            for t_date in tuesday_dates:
                t_str = t_date.strftime("%Y-%m-%d")
                win = [wd for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)] if wd in current_dates_set]
                uncovered_B_tue[t_str] = model.NewConstant(0 if any(wd in manual_b_days for wd in win) else 1)

        # -------------------------------------------------------------
        # 11c. WÄSCHE (W): Dienstags (+/- 1 Tag), Azubi-Abwechslung & Notfall-Vertretung
        # -------------------------------------------------------------
        uncovered_W_tue = {}
        w_penalties = []
        w_allowed_days: Set[datetime.date] = set()
        for t_date in tuesday_dates:
            for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)]:
                if wd in current_dates_set:
                    w_allowed_days.add(wd)

        manual_w_days = {
            d_val for d_val in current_dates
            if any(
                (e.id, d_val) in normalized_manual and "W" in normalized_manual[(e.id, d_val)][:2]
                for e in employees_qs
            )
        }

        for d in current_dates:
            d_str = d.strftime("%Y-%m-%d")
            if d not in w_allowed_days or not waesche_names:
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        model.Add(x1[e.short_name, d_str, "W"] == 0)
                        model.Add(x2[e.short_name, d_str, "W"] == 0)
            else:
                for e in employees_qs:
                    if (e.id, d) not in normalized_manual:
                        if e.short_name not in waesche_names:
                            model.Add(x1[e.short_name, d_str, "W"] == 0)
                            model.Add(x2[e.short_name, d_str, "W"] == 0)
                        else:
                            model.Add(x2[e.short_name, d_str, "W"] <= x1[e.short_name, d_str, "W"])
                for e in employees_qs:
                    if e.short_name in w_fallback and (e.id, d) not in normalized_manual:
                        w_penalties.append(x1[e.short_name, d_str, "W"] * 300)

        if waesche_names:
            w_auto_on_day = {}
            for d in w_allowed_days:
                d_str = d.strftime("%Y-%m-%d")
                w_auto_on_day[d_str] = model.NewBoolVar(f"w_auto_{d_str}")
                auto_w_emps = [e.short_name for e in employees_qs if e.short_name in waesche_names and (e.id, d) not in normalized_manual]
                if auto_w_emps:
                    model.Add(sum(x1[w, d_str, "W"] for w in auto_w_emps) == w_auto_on_day[d_str])
                else:
                    model.Add(w_auto_on_day[d_str] == 0)

            w_week_az = {}
            for t_idx, t_date in enumerate(tuesday_dates):
                t_str = t_date.strftime("%Y-%m-%d")
                win = [wd for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)] if wd in current_dates_set]
                if any(wd in manual_w_days for wd in win):
                    uncovered_W_tue[t_str] = model.NewConstant(0)
                    for wd in win:
                        model.Add(w_auto_on_day[wd.strftime("%Y-%m-%d")] == 0)
                else:
                    uncovered_W_tue[t_str] = model.NewBoolVar(f"uncovered_W_tue_{t_str}")
                    model.Add(sum(w_auto_on_day[wd.strftime("%Y-%m-%d")] for wd in win) + uncovered_W_tue[t_str] == 1)
                    for wd in win:
                        if wd != t_date:
                            w_penalties.append(w_auto_on_day[wd.strftime("%Y-%m-%d")] * 40)

                for az in w_azubis:
                    w_week_az[(t_idx, az)] = model.NewBoolVar(f"w_az_{t_idx}_{az}")
                    az_id = next(e.id for e in employees_qs if e.short_name == az)
                    manual_az_w = sum(
                        1 for wd in win
                        if (az_id, wd) in normalized_manual and "W" in normalized_manual[(az_id, wd)][:2]
                    )
                    if manual_az_w >= 1:
                        model.Add(w_week_az[(t_idx, az)] == 1)
                    else:
                        model.Add(sum(x1[az, wd.strftime("%Y-%m-%d"), "W"] for wd in win) == w_week_az[(t_idx, az)])

            for t_idx in range(len(tuesday_dates) - 1):
                for az in w_azubis:
                    same_w = model.NewBoolVar(f"same_w_{t_idx}_{az}")
                    model.Add(same_w <= w_week_az[(t_idx, az)])
                    model.Add(same_w <= w_week_az[(t_idx + 1, az)])
                    w_penalties.append(same_w * 40)
        else:
            for t_date in tuesday_dates:
                t_str = t_date.strftime("%Y-%m-%d")
                win = [wd for wd in [t_date - timedelta(days=1), t_date, t_date + timedelta(days=1)] if wd in current_dates_set]
                uncovered_W_tue[t_str] = model.NewConstant(0 if any(wd in manual_w_days for wd in win) else 1)

        # -------------------------------------------------------------
        # 12. WOCHEN-GLÄTTUNG: Max 5 Tage pro Kalenderwoche (CHEF weich max 4)
        # -------------------------------------------------------------
        calendar_weeks = defaultdict(list)
        w_nr = 1
        for d in current_dates:
            calendar_weeks[w_nr].append(d.strftime("%Y-%m-%d"))
            if d.weekday() == 6:
                w_nr += 1

        blocked_off: Dict[str, Set[str]] = {e.short_name: set(sc_hard_free.get(e.id, ())) for e in employees_qs}
        emp_name_by_id = {e.id: e.short_name for e in employees_qs}
        for ab in approved_absences:
            if ab.absence_type in ["U", "F", "KR", "-"] and ab.employee_id in emp_name_by_id:
                cur = max(ab.start_date, current_dates[0])
                end = min(ab.end_date, current_dates[-1])
                if cur <= end:
                    delta = (end - cur).days
                    for i in range(delta + 1):
                        target_d = (cur + timedelta(days=i)).strftime("%Y-%m-%d")
                        blocked_off[emp_name_by_id[ab.employee_id]].add(target_d)

        # Auch manuell gesetztes Frei ("F", "-", "U", "KR") als nicht verfügbar zählen!
        for (emp_id, override_date), (_t1, _t2, working, _hm) in normalized_manual.items():
            if not working and emp_id in emp_name_by_id and override_date in current_dates_set:
                blocked_off[emp_name_by_id[emp_id]].add(override_date.strftime("%Y-%m-%d"))

        chef_week_penalties = []
        for emp in employees_qs:
            if emp.role_type in SCHEDULED_ROLES | {"CHEF"}:
                manual_work_days = {
                    d_val.strftime("%Y-%m-%d")
                    for (emp_id, d_val), (_t1, _t2, working, _hm) in normalized_manual.items()
                    if emp_id == emp.id and working and d_val in current_dates_set
                }
                for week_idx, w_days in calendar_weeks.items():
                    verfuegbare_tage = [
                        t_str for t_str in w_days
                        if t_str not in blocked_off[emp.short_name]
                        and _employee_is_available_on(emp, datetime.date.fromisoformat(t_str), global_start_date)
                        and (
                            emp.get_weekly_hours_on(datetime.date.fromisoformat(t_str)) > 0
                            or t_str in manual_work_days
                        )
                    ]
                    fixed_manual_days = sum(t_str in manual_work_days for t_str in w_days)
                    week_start = datetime.date.fromisoformat(w_days[0])
                    week_start -= timedelta(days=week_start.weekday())
                    max_woche = max(min(_weekly_workday_goal(emp, week_start), len(verfuegbare_tage)), fixed_manual_days)
                    model.Add(
                        sum(is_working[emp.short_name, t_str] for t_str in w_days) <= max_woche
                    )
            if emp.role_type == "CHEF":
                for week_idx, w_days in calendar_weeks.items():
                    if len(w_days) >= 5:
                        over_4 = model.NewIntVar(0, len(w_days), f"chef_over4_{emp.short_name}_{week_idx}")
                        model.Add(sum(is_working[emp.short_name, t_str] for t_str in w_days) - 4 <= over_4)
                        chef_week_penalties.append(over_4 * 40)

        # -------------------------------------------------------------
        # 13. MONATLICHE ZIELTAGE
        # -------------------------------------------------------------
        chef_month_penalties = []
        for emp in employees_qs:
            manual_work_dates = {
                d_val.strftime("%Y-%m-%d")
                for (emp_id, d_val), (_t1, _t2, working, _hm) in normalized_manual.items()
                if emp_id == emp.id and working and d_val in current_dates_set
            }
            fixed_manual_work_count = len(manual_work_dates)
            if emp.role_type in REGULAR_CONTRACT_ROLES:
                verf_monat = [
                    d.strftime("%Y-%m-%d") for d in current_dates
                    if d.strftime("%Y-%m-%d") not in blocked_off[emp.short_name]
                    and d.weekday() in emp.allowed_weekdays
                    and _employee_is_available_on(emp, d, global_start_date)
                    and (
                        emp.get_weekly_hours_on(d) > 0
                        or d.strftime("%Y-%m-%d") in manual_work_dates
                    )
                ]
                available_by_week = {
                    t_str for t_str in verf_monat
                }
                soll_monat = 0
                for w_days in calendar_weeks.values():
                    week_start = datetime.date.fromisoformat(w_days[0])
                    week_start -= timedelta(days=week_start.weekday())
                    weekly_target = _weekly_workday_goal(emp, week_start)
                    available_days = sum(t_str in available_by_week for t_str in w_days)
                    soll_monat += min(weekly_target, available_days)
                ziel_min = min(soll_monat, len(verf_monat), emp.max_days_month)
                ziel_max = min(soll_monat, emp.max_days_month)
                under_ziel = model.NewIntVar(0, max(0, ziel_min), f"under_ziel_{emp.short_name}")
                model.Add(
                    sum(is_working[emp.short_name, d.strftime("%Y-%m-%d")] for d in current_dates) + under_ziel >= ziel_min
                )
                chef_month_penalties.append(under_ziel * (25 if emp.role_type == "CHEF" else 500))
                model.Add(
                    sum(is_working[emp.short_name, d.strftime("%Y-%m-%d")] for d in current_dates)
                    <= max(ziel_max, fixed_manual_work_count)
                )
            else:
                model.Add(
                    sum(is_working[emp.short_name, d.strftime("%Y-%m-%d")] for d in current_dates)
                    <= max(emp.max_days_month, fixed_manual_work_count)
                )

        # -------------------------------------------------------------
        # 14. ZIELFUNKTION
        # -------------------------------------------------------------
        penalties = []
        penalties.extend(b_shift_penalties)
        penalties.extend(b_consec_penalties)
        penalties.extend(w_penalties)
        penalties.extend(chef_week_penalties)
        penalties.extend(chef_month_penalties)
        penalties.append(uncovered_B_azubi * 10000)

        for t_str, var in uncovered_B_tue.items():
            penalties.append(var * 100000)
        for t_str, var in uncovered_W_tue.items():
            penalties.append(var * 100000)

        for emp_name, s_str in sc_soft_free:
            penalties.append(is_working[emp_name, s_str] * 35)

        if trainer_names and azubi_names:
            for az in azubi_names:
                has_pg = model.NewBoolVar(f"has_pg_{az}")
                model.Add(
                    sum(has_pg_day[(az, d.strftime("%Y-%m-%d"))] for d in current_dates) >= has_pg
                )
                model.Add(
                    sum(has_pg_day[(az, d.strftime("%Y-%m-%d"))] for d in current_dates) <= len(current_dates) * has_pg
                )
                penalties.append((1 - has_pg) * 300)

        for d in current_dates:
            d_str = d.strftime("%Y-%m-%d")

            penalties.append(uncovered_KL[d_str] * 100000)
            penalties.append(uncovered_FD[d_str] * 100000)
            penalties.append(uncovered_S[d_str] * 100000)
            penalties.append(uncovered_HL[d_str] * 100000)
            penalties.append(uncovered_M[d_str] * 100000)
            penalties.append(uncovered_HR[d_str] * 100000)
            penalties.append(uncovered_K[d_str] * 100000)
            penalties.append(uncovered_K_abend[d_str] * 100000)
            penalties.append(uncovered_H[d_str] * 100000)

            for emp in employees_qs:
                if emp.role_type == "MINI":
                    penalties.append(is_working[emp.short_name, d_str] * 50)
                elif emp.role_type == "LEITUNG":
                    # Leitung bleibt Notfallreserve: erst nach regulären Kräften, aber vor einer offenen Lücke.
                    penalties.append(is_working[emp.short_name, d_str] * 500)
                    # Küche ist für Leitung die allerletzte Option, auch ohne im Formular gepflegte Präferenzen.
                    penalties.append(x1[emp.short_name, d_str, "K"] * 200)
                    penalties.append(x2[emp.short_name, d_str, "K"] * 200)

                prefs = getattr(emp, "preferences", {}) or {}
                for task, cost in prefs.items():
                    if cost > 0 and task in TASKS_SET and task not in ["-", "U", "SC", "KR"]:
                        penalties.append(x1[emp.short_name, d_str, task] * cost)
                        penalties.append(x2[emp.short_name, d_str, task] * cost)

                if (emp.id, d) not in normalized_manual:
                    slot_preferences = active_slot_preferences_by_employee_date.get((emp.id, d), set())
                    if "FULL" in slot_preferences:
                        penalties.append(
                            is_working[emp.short_name, d_str] * RECURRING_SLOT_PREFERENCE_PENALTY
                        )
                    else:
                        if "MORNING" in slot_preferences:
                            penalties.append(
                                (1 - x1[emp.short_name, d_str, "-"]) * RECURRING_SLOT_PREFERENCE_PENALTY
                            )
                            penalties.append(m_task[emp.short_name, d_str] * RECURRING_SLOT_PREFERENCE_PENALTY)
                        if "AFTERNOON" in slot_preferences:
                            penalties.append(
                                (1 - x2[emp.short_name, d_str, "-"]) * RECURRING_SLOT_PREFERENCE_PENALTY
                            )

        for emp in employees_qs:
            if emp.role_type in (SCHEDULED_ROLES | {"CHEF"}):
                bonus = -25 if emp.role_type == "CHEF" else -10
                for i in range(len(current_dates) - 1):
                    d1_str = current_dates[i].strftime("%Y-%m-%d")
                    d2_str = current_dates[i + 1].strftime("%Y-%m-%d")
                    free_pair = model.NewBoolVar(f"free_pair_{emp.short_name}_{d1_str}")
                    model.Add(free_pair <= is_working[emp.short_name, d1_str].Not())
                    model.Add(free_pair <= is_working[emp.short_name, d2_str].Not())
                    model.Add(
                        free_pair >= is_working[emp.short_name, d1_str].Not()
                        + is_working[emp.short_name, d2_str].Not() - 1
                    )
                    penalties.append(free_pair * bonus)

        for emp in employees_qs:
            if "FD" in emp.skills:
                for i in range(len(current_dates) - 1):
                    d1_str = current_dates[i].strftime("%Y-%m-%d")
                    d2_str = current_dates[i + 1].strftime("%Y-%m-%d")
                    same_fd = model.NewBoolVar(f"same_fd_{emp.short_name}_{d1_str}")
                    model.Add(same_fd <= has_fd[emp.short_name, d1_str])
                    model.Add(same_fd <= has_fd[emp.short_name, d2_str])
                    penalties.append(same_fd * -30)

        model.Minimize(sum(penalties))

        # -------------------------------------------------------------
        # 15. SOLVER STARTEN & IN DATENBANK SCHREIBEN
        # -------------------------------------------------------------
        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = settings.SOLVER_MAX_TIME_SECONDS
        solver.parameters.num_search_workers = settings.SOLVER_WORKERS
        solver.parameters.log_search_progress = False

        status = solver.Solve(model)

        if status in [cp.OPTIMAL, cp.FEASIBLE]:
            new_assignments = []
            uncovered_report = []
            seen_keys = set()

            for d in current_dates:
                d_str = d.strftime("%Y-%m-%d")
                for emp in employees_qs:
                    key = (emp.id, d)
                    seen_keys.add(key)

                    if key in manual_overrides:
                        orig_s1, orig_s2, orig_hm = manual_overrides[key]
                        new_assignments.append(DailyShiftAssignment(
                            roster=roster,
                            date=d,
                            employee=emp,
                            slot1=orig_s1,
                            slot2=orig_s2,
                            has_m=orig_hm,
                            is_manually_edited=True,
                        ))
                        continue

                    s1 = next(t for t in TASKS if solver.Value(x1[emp.short_name, d_str, t]) == 1)
                    s2 = next(t for t in TASKS if solver.Value(x2[emp.short_name, d_str, t]) == 1)

                    if solver.Value(is_working[emp.short_name, d_str]) == 0:
                        if fixed_absence_map.get(key) == "-":
                            slot1, slot2 = "-", "-"
                        elif s1 == "-":
                            slot1, slot2 = ("-", "-") if emp.role_type == "LEITUNG" else ("F", "-")
                        else:
                            slot1, slot2 = s1, s2
                    else:
                        slot1, slot2 = s1, s2

                    has_m_val = bool(solver.Value(m_task[emp.short_name, d_str]))

                    new_assignments.append(DailyShiftAssignment(
                        roster=roster,
                        date=d,
                        employee=emp,
                        slot1=slot1,
                        slot2=slot2,
                        has_m=has_m_val,
                        is_manually_edited=False,
                    ))

                # Uncovered tasks sammeln
                offen = []
                if solver.Value(uncovered_KL[d_str]) > 0:
                    offen.append("KL")
                fd_val = solver.Value(uncovered_FD[d_str])
                if fd_val > 0:
                    offen.append(f"{fd_val}xFD" if fd_val > 1 else "FD")
                if solver.Value(uncovered_S[d_str]) > 0:
                    s_val = solver.Value(uncovered_S[d_str])
                    offen.append(f"{s_val}xS" if s_val > 1 else "S")
                if solver.Value(uncovered_HL[d_str]) > 0:
                    offen.append("HL")
                if solver.Value(uncovered_M[d_str]) > 0:
                    offen.append("M")
                if solver.Value(uncovered_HR[d_str]) > 0:
                    offen.append("HR")
                k_val = solver.Value(uncovered_K[d_str])
                if k_val > 0:
                    offen.append(f"{k_val}xK")
                ka_val = solver.Value(uncovered_K_abend[d_str])
                if ka_val > 0:
                    offen.append(f"{ka_val}xK(Abend)")
                h_val = solver.Value(uncovered_H[d_str])
                if h_val > 0:
                    offen.append(f"{h_val}xH")
                if d_str in uncovered_B_tue and solver.Value(uncovered_B_tue[d_str]) > 0:
                    offen.append("B")
                if d_str in uncovered_W_tue and solver.Value(uncovered_W_tue[d_str]) > 0:
                    offen.append("W")
                if offen:
                    uncovered_report.append(f"{d_str}: {', '.join(offen)}")

            if solver.Value(uncovered_B_azubi) > 0:
                uncovered_report.append("Monat: 1x Azubi-Bürotag (B) offen")

            for (emp_id, d_val), (orig_s1, orig_s2, orig_hm) in manual_overrides.items():
                if (emp_id, d_val) not in seen_keys:
                    new_assignments.append(DailyShiftAssignment(
                        roster=roster,
                        date=d_val,
                        employee_id=emp_id,
                        slot1=orig_s1,
                        slot2=orig_s2,
                        has_m=orig_hm,
                        is_manually_edited=True,
                    ))

            for assignment in DailyShiftAssignment.objects.filter(roster=roster, employee__role_type="ORT").select_related("employee"):
                key = (assignment.employee_id, assignment.date)
                if assignment.date in current_dates and key not in seen_keys and _employee_is_available_on(
                    assignment.employee, assignment.date, global_start_date,
                ):
                    new_assignments.append(DailyShiftAssignment(
                        roster=roster, date=assignment.date, employee_id=assignment.employee_id,
                        slot1=assignment.slot1, slot2=assignment.slot2, has_m=assignment.has_m,
                        is_manually_edited=True,
                    ))
                    seen_keys.add(key)

            with transaction.atomic():
                DailyShiftAssignment.objects.filter(roster=roster).delete()
                DailyShiftAssignment.objects.bulk_create(new_assignments)

                from apps.absences.services import cleanup_orphaned_open_gaps
                cleanup_orphaned_open_gaps(roster)
                roster.status = "READY"
                roster.error_message = "\n".join(uncovered_report) if uncovered_report else ""
                roster.save()

            msg = "Dienstplan erfolgreich generiert und in Datenbank gespeichert!"
            if uncovered_report:
                msg += "\n\n⚠️ Ungedeckte Schichten:\n" + "\n".join(uncovered_report)
            return True, msg

        else:
            status_name = {
                cp.INFEASIBLE: "INFEASIBLE",
                cp.MODEL_INVALID: "MODEL_INVALID",
                cp.UNKNOWN: "UNKNOWN",
                cp.FEASIBLE: "FEASIBLE",
                cp.OPTIMAL: "OPTIMAL",
            }.get(status, str(status))
            error_msg = f"Solver-Status {status_name}: Keine gültige Lösung gefunden. Bitte Bedingungen, Schichten oder Urlaube prüfen!"
            print(error_msg)
            roster.status = "FAILED"
            roster.error_message = error_msg
            roster.save()
            return False, error_msg

    except Exception as e:
        logger.exception("Fehler bei Dienstplanberechnung für %02d/%04d", month, year)
        error_details = traceback.format_exc()
        try:
            roster.status = "FAILED"
            roster.error_message = f"Unerwarteter Fehler bei der Berechnung: {e}"
            roster.save(update_fields=["status", "error_message"])
        except Exception:
            logger.exception("Fehlerstatus für Dienstplan %02d/%04d konnte nicht gespeichert werden", month, year)
        return False, f"{e}\n{error_details}"

    finally:
        connection.close()