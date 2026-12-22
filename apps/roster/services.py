import datetime
from typing import Dict, List, Tuple

from apps.common.display_labels import task_display_label
from apps.common.models import GlobalSettings

GERMAN_MONTHS = [
    "",
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
]

GERMAN_WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

ROLE_SORT_ORDER = {
    "LEITUNG": -1,
    "CHEF": 0,
    "FEST": 1,
    "PART_TIME": 2,
    "FSJ": 3,
    "AZUBI": 4,
    "FERIE": 5,
    "MINI": 6,
    "ORT": 7,
}

# (code, label, zeit_info)
TASK_META: List[Tuple[str, str, str]] = [
    ("F", "Frei", "Freier Tag"),
    ("A", "Auswärts arbeiten", "Auswärts arbeiten"),
    ("M", "Mitarbeiterfrühstück", "ab 06:45 Uhr"),
    ("KL", "Küchenleitung", "Küchendienst / Leitung"),
    ("K", "Küche", "Küchendienst"),
    ("FD", "Frühdienst", "Gästefrühstück & Vorbereitung"),
    ("S", "Spüler", "Spüldienst"),
    ("H", "Hausputz", "Hausputz"),
    ("HR", "Hausrunde", "Hausrunde"),
    ("HL", "Hausputzleitung", "Hausputzleitung"),
    ("W", "Wäsche", "Wäschepflege"),
    ("B", "Büro", "Büro"),
    ("P", "Projekt / Hausmeister", "Projektzeit / Hausmeister"),
    ("P_gruen", "Projekt (Ausbildung)", "Projektzeit Ausbildung"),
    ("U", "Urlaub", "Urlaub"),
    ("KR", "Krank", "Krankmeldung"),
    ("SC", "Schule", "Berufsschule / Seminar"),
    ("-", "Kein Dienst (-)", "Kein Einsatz"),
]

TASK_INFO_MAP: Dict[str, Tuple[str, str]] = {
    code: (label, time_info) for code, label, time_info in TASK_META
}
TASK_INFO_MAP["kr"] = TASK_INFO_MAP["KR"]

SLOT1_CHOICES: List[Tuple[str, str]] = [
    (code, f"{'kr' if code == 'KR' else code} – {label}")
    for code, label, _ in TASK_META
    if code != "M"
]

SLOT2_CHOICES: List[Tuple[str, str]] = [
    ("-", "- – Kein Dienst / Frei"),
] + [
    (code, f"{'kr' if code == 'KR' else code} – {label}")
    for code, label, _ in TASK_META
    if code not in ("M", "-")
]

VALID_SLOT_CODES = {code for code, _ in SLOT1_CHOICES} | {code for code, _ in SLOT2_CHOICES}

SHIFT_STYLE_MAP: Dict[str, str] = {
    "M": "bg-pink-600 text-white font-semibold",
    "KL": "bg-red-600 text-white font-semibold",
    "K": "bg-lime-300 text-gray-900 font-semibold",
    "FD": "bg-blue-600 text-white font-semibold",
    "S": "bg-purple-600 text-white font-semibold",
    "H": "bg-cyan-300 text-gray-900 font-semibold",
    "HR": "bg-cyan-300 text-gray-900 font-semibold",
    "HL": "bg-cyan-300 text-gray-900 font-semibold",
    "P": "bg-yellow-300 text-gray-900 font-semibold",
    "A": "bg-orange-500 text-white font-semibold",
    "P_gruen": "bg-green-600 text-white font-semibold",
    "W": "bg-white text-gray-900 font-semibold ring-1 ring-inset ring-gray-300",
    "B": "bg-white text-gray-900 font-semibold ring-1 ring-inset ring-gray-300",
    "U": "bg-white text-red-600 font-bold",
    "KR": "bg-white text-red-600 font-bold",
    "kr": "bg-white text-red-600 font-bold",
    "F": "bg-gray-50 text-gray-500 font-medium",
    "SC": "bg-gray-50 text-gray-600 font-medium",
    "-": "bg-gray-50 text-gray-400 font-medium",
}


def get_shift_style(slot1: str, has_m: bool = False, slot2: str = "-", approved_free_wish: bool = False) -> str:
    """Gibt die Tailwind-Klassen einer Schichtzelle anhand des ersten (oder zweiten) Dienstes zurück."""
    if approved_free_wish and slot1 == "F" and not has_m and slot2 in ("", "-", "F"):
        return "bg-white text-red-600 font-bold"
    if has_m:
        return SHIFT_STYLE_MAP["M"]
    key = (slot1 or "-").strip()
    if key in ("-", "F", ""):
        s2_key = (slot2 or "-").strip()
        if s2_key not in ("-", "F", ""):
            key = s2_key
    if key.upper() == "KR":
        key = "KR"
    return SHIFT_STYLE_MAP.get(key, "bg-gray-50 text-gray-700 font-medium")


def get_task_meta(settings_object=None) -> List[Tuple[str, str, str]]:
    task_meta = []
    for code, default_label, time_info in TASK_META:
        label = task_display_label(code, default_label, settings_object)
        if label != default_label:
            time_info = ""
        task_meta.append((code, label, time_info))
    return task_meta


def get_task_info_map(settings_object=None) -> Dict[str, Tuple[str, str]]:
    task_info_map = {
        code: (label, time_info)
        for code, label, time_info in get_task_meta(settings_object)
    }
    task_info_map["kr"] = task_info_map["KR"]
    return task_info_map


def get_slot_choices(settings_object=None):
    task_meta = get_task_meta(settings_object)
    slot1_choices = [
        (code, f"{'kr' if code == 'KR' else code} – {label}")
        for code, label, _ in task_meta
        if code != "M"
    ]
    slot2_choices = [("-", "- – Kein Dienst / Frei")] + [
        (code, f"{'kr' if code == 'KR' else code} – {label}")
        for code, label, _ in task_meta
        if code not in ("M", "-")
    ]
    return slot1_choices, slot2_choices


def get_task_legend(settings_object=None):
    return [
        {
            "code": code,
            "label": label,
            "style_classes": get_shift_style(code, has_m=code == "M"),
        }
        for code, label, _ in get_task_meta(settings_object)
    ]


def format_booking_columns(day: datetime.date, active_bookings: list) -> dict:
    """Formatiert Gästeanzahl, Gruppennamen und Info-Text für einen Tag (' / '-getrennt)."""
    guest_count = 0
    group_parts = []
    info_parts = []
    booking_ids = []

    for b in active_bookings:
        booking_ids.append(b.id)
        guest_count += b.guest_count
        group_name = ((b.group_profile.name if b.group_profile else "") or b.custom_name or "").strip()
        if group_name:
            group_parts.append(group_name)

        info_text = (b.info_text or "").strip()
        if info_text:
            info_parts.append(info_text)
        else:
            meal_hints = []
            if b.start_date == day and b.arrival_meal:
                meal_hints.append(f"zum {b.arrival_meal}")
            if b.end_date == day and b.departure_meal:
                meal_hints.append(f"nach {b.departure_meal}")
            if meal_hints:
                info_parts.append(", ".join(meal_hints))

    return {
        "guests": str(guest_count) if active_bookings else "",
        "groups": " / ".join(group_parts),
        "info": " / ".join(info_parts),
        "signature": tuple(booking_ids),
    }


def compute_uncovered_for_day(bedarf: dict, day_assignments: list, settings_object=None) -> List[str]:
    """Berechnet unbesetzte Dienste für einen Tag basierend auf Tagesbedarf und Zuweisungen."""
    if not bedarf:
        return []

    offen: List[str] = []

    if "M" in bedarf and getattr(settings_object, "staff_breakfast_enabled", True):
        if not any(a.has_m for a in day_assignments):
            offen.append("M")

    if "KL" in bedarf:
        has_kl_1 = any(a.slot1 == "KL" for a in day_assignments)
        has_kl_2 = any(a.slot2 == "KL" for a in day_assignments)
        if not (has_kl_1 and has_kl_2):
            offen.append("KL")
    elif "KL/-" in bedarf:
        if not any(a.slot1 == "KL" for a in day_assignments):
            offen.append("KL")

    k_need = bedarf.get("K", 0) + bedarf.get("K_intern", 0)
    if k_need > 0:
        k_have = sum(1 for a in day_assignments if a.slot1 == "K")
        if k_have < k_need:
            diff = k_need - k_have
            offen.append(f"{diff}xK" if diff > 1 else "K")

    if "FD_ganztag" in bedarf:
        if not (any(a.slot1 == "FD" for a in day_assignments) and any(a.slot2 == "FD" for a in day_assignments)):
            offen.append("FD")
    elif "FD_anreise" in bedarf:
        if not any(a.slot2 == "FD" for a in day_assignments):
            offen.append("FD")
    elif "FD_abreise" in bedarf:
        if not any(a.slot1 == "FD" for a in day_assignments):
            offen.append("FD")

    if "S" in bedarf:
        s_need = bedarf.get("S", 1)
        s_have = min(
            sum(1 for a in day_assignments if a.slot1 == "S"),
            sum(1 for a in day_assignments if a.slot2 == "S"),
        )
        if s_have < s_need:
            diff = s_need - s_have
            offen.append(f"{diff}xS" if diff > 1 else "S")
    elif "S_halb" in bedarf:
        s_need = bedarf.get("S_halb", 1)
        s_have = sum(1 for a in day_assignments if a.slot1 == "S")
        if s_have < s_need:
            diff = s_need - s_have
            offen.append(f"{diff}xS" if diff > 1 else "S")
    elif "S_abend" in bedarf:
        s_need = bedarf.get("S_abend", 1)
        s_have = sum(1 for a in day_assignments if a.slot2 == "S")
        if s_have < s_need:
            diff = s_need - s_have
            offen.append(f"{diff}xS" if diff > 1 else "S")
    elif "S_halb_flex" in bedarf:
        if not any(a.slot1 == "S" or a.slot2 == "S" for a in day_assignments):
            offen.append("S")

    if "HL" in bedarf:
        if not (any(a.slot1 == "HL" for a in day_assignments) and any(a.slot2 == "HL" for a in day_assignments)):
            offen.append("HL")

    if "Hausrunde" in bedarf and getattr(settings_object, "house_round_enabled", True):
        if not any(a.slot1 == "HR" or a.slot2 == "HR" for a in day_assignments):
            offen.append("HR")

    h_need = bedarf.get("H", 0)
    if h_need > 0:
        h_have = sum(1 for a in day_assignments if a.slot1 == "H")
        if h_have < h_need:
            diff = h_need - h_have
            offen.append(f"{diff}xH" if diff > 1 else "H")

    if "B_wochentag" in bedarf and getattr(settings_object, "office_enabled", True):
        if not (any(a.slot1 == "B" for a in day_assignments) and any(a.slot2 == "B" for a in day_assignments)):
            offen.append("B")
    if "W_Azubi" in bedarf and getattr(settings_object, "laundry_enabled", True):
        if not any(a.slot1 == "W" for a in day_assignments):
            offen.append("W")

    return offen


def describe_shift_for_employee(slot1: str, slot2: str, has_m: bool, settings_object=None) -> dict:
    """Erstellt verständliche Titel und Detailzeilen für die mobile Kartenansicht."""
    s1 = (slot1 or "-").strip()
    s2 = (slot2 or "-").strip()
    task_info_map = get_task_info_map(settings_object)
    m_label = task_display_label("M", "M", settings_object)

    details: List[str] = []
    if has_m:
        details.append(f"{task_info_map['M'][0]} (ab 06:45 Uhr)")

    if s1 in ("F", "-") and s2 in ("-", "") and not has_m:
        return {
            "headline": task_info_map["F"][0],
            "details": ["Kein Dienst eingeteilt"],
            "is_off": True,
        }

    if s1 == "U":
        leave_label = task_info_map["U"][0]
        leave_detail = "Genehmigter Urlaub" if leave_label == "Urlaub" else f"Genehmigter {leave_label}"
        return {"headline": leave_label, "details": [leave_detail], "is_off": True}
    if s1.upper() == "KR":
        return {"headline": task_info_map["KR"][0], "details": [task_info_map["KR"][1]], "is_off": True}
    if s1 == "SC":
        school_label = task_info_map["SC"][0]
        school_detail = "Schul- bzw. Seminartag" if school_label == "Berufsschule / Seminar" else school_label
        return {"headline": school_label, "details": [school_detail], "is_off": False}

    label1, info1 = task_info_map.get(s1, (s1, ""))
    label2, info2 = task_info_map.get(s2, (s2, ""))
    m_prefix = f"{m_label} + " if m_label != "M" else "M + "

    if s1 == s2:
        headline = f"{m_prefix if has_m else ''}{label1}"
        details.append(f"Ganztags: {label1}" + (f" ({info1})" if info1 and info1 != label1 else ""))
    elif s2 in ("-", ""):
        headline = f"{m_prefix if has_m else ''}{label1} (Halbtags)"
        if s1 not in ("F", "-"):
            details.append(f"Vormittag: {label1}" + (f" ({info1})" if info1 and info1 != label1 else ""))
        details.append("Nachmittag: Frei")
    else:
        headline = f"{m_prefix if has_m else ''}{label1} / {label2}"
        if s1 not in ("F", "-"):
            details.append(f"Vormittag: {label1}")
        details.append(f"Nachmittag: {label2}")

    return {
        "headline": headline,
        "details": details,
        "is_off": False,
    }


def build_monthly_roster_data(
    year: int, month: int, roster, current_profile, today: datetime.date, cards_only: bool = False,
) -> dict:
    """Baut Tabellenzeilen, Mitarbeiterliste und Kartenansicht für einen Monat auf."""
    import calendar
    from datetime import timedelta
    from apps.absences.models import AbsenceRequest
    from apps.bookings.models import Booking
    from apps.common.services.solver_service import ermittle_tages_bedarfe
    from apps.roster.models import DailyShiftAssignment
    from apps.users.models import EmployeeProfile

    employees = (
        [current_profile] if current_profile is not None else []
    ) if cards_only else list(EmployeeProfile.objects.filter(user__is_active=True).select_related("user"))
    num_days = calendar.monthrange(year, month)[1]
    current_dates = [datetime.date(year, month, d) for d in range(1, num_days + 1)]
    if roster is not None and (not cards_only or current_profile is not None):
        shifts_query = DailyShiftAssignment.objects.filter(roster=roster)
        if cards_only:
            shifts_query = shifts_query.filter(employee=current_profile)
        roster_shifts = list(shifts_query.select_related("employee"))
    else:
        roster_shifts = []
    if not cards_only:
        ort_with_shifts = {
            shift.employee_id for shift in roster_shifts
            if shift.employee.role_type == "ORT" and shift.date in current_dates and (
                shift.has_m or any(code not in ("", "-", "F", "U", "KR", "SC", "P") for code in (shift.slot1, shift.slot2))
            )
        }
        month_start, month_end = current_dates[0].isoformat(), current_dates[-1].isoformat()
        employees = sorted(
            [employee for employee in employees if (
                (employee.role_type != "FERIE" or any(
                    period["start"] <= month_end and period["end"] >= month_start
                    for period in employee.availability_periods
                )) and (employee.role_type != "ORT" or employee.id in ort_with_shifts)
            )],
            key=lambda e: (ROLE_SORT_ORDER.get(e.role_type, 99), e.short_name.lower()),
        )

    assignments_by_key = {}
    assignments_by_date = {}
    manual_edits_count = 0
    has_existing_plan = False

    if roster is not None:
        for shift in roster_shifts:
            assignments_by_key[(shift.date, shift.employee_id)] = shift
            assignments_by_date.setdefault(shift.date, []).append(shift)
            if shift.is_manually_edited:
                manual_edits_count += 1
        has_existing_plan = roster.status in ("READY", "FAILED")

    approved_absences_by_key = {}
    approved_free_wish_keys = set()
    absences_query = AbsenceRequest.objects.filter(
        status="APPROVED",
        start_date__lte=current_dates[-1],
        end_date__gte=current_dates[0],
    )
    if cards_only:
        absences_query = absences_query.filter(employee=current_profile) if current_profile is not None else absences_query.none()
    for ab in absences_query.select_related("employee"):
        if ab.absence_type == "F":
            cur = max(ab.start_date, current_dates[0])
            end = min(ab.end_date, current_dates[-1])
            while cur <= end:
                approved_free_wish_keys.add((cur, ab.employee_id))
                cur += timedelta(days=1)
        cur = max(ab.start_date, current_dates[0])
        end = min(ab.end_date, current_dates[-1])
        while cur <= end:
            approved_absences_by_key.setdefault((cur, ab.employee_id), ab.absence_type)
            cur += timedelta(days=1)

    bookings = list(
        Booking.objects.filter(
            start_date__lte=current_dates[-1] if cards_only else current_dates[-1] + timedelta(days=2),
            end_date__gte=current_dates[0] if cards_only else current_dates[0] - timedelta(days=3),
        ).select_related("group_profile").order_by("start_date", "id")
    )
    global_settings = GlobalSettings.load()
    tages_bedarfe = {} if cards_only else ermittle_tages_bedarfe(
        current_dates, bookings, settings_object=global_settings,
    )[0]

    days_rows = []
    my_days = []
    prev_signature = None

    for day in current_dates:
        d_str = day.strftime("%Y-%m-%d")
        weekday_short = GERMAN_WEEKDAYS[day.weekday()]
        is_weekend = day.weekday() >= 5
        active_bookings = [b for b in bookings if b.start_date <= day <= b.end_date]
        booking_cols = format_booking_columns(day, active_bookings)
        group_changed = prev_signature is not None and booking_cols["signature"] != prev_signature
        prev_signature = booking_cols["signature"]

        day_cells = []
        for emp in employees:
            assignment = assignments_by_key.get((day, emp.id))
            is_available = emp.is_available_on(day)
            if assignment is not None:
                slot1, slot2, has_m = assignment.slot1, assignment.slot2, assignment.has_m
                display_code = assignment.display_code
                style_classes = get_shift_style(slot1, has_m, slot2)
                is_manual, assignment_id = assignment.is_manually_edited, assignment.id
            elif (day, emp.id) in approved_absences_by_key:
                ab_type = approved_absences_by_key[(day, emp.id)]
                slot1, slot2, has_m = ab_type, "-", False
                display_code = "kr" if ab_type == "KR" else ab_type
                style_classes = get_shift_style(slot1, False)
                is_manual, assignment_id = False, None
            else:
                is_leitung = emp.role_type == "LEITUNG"
                slot1, slot2, has_m = ("-", "-", False) if is_leitung else ("F", "-", False)
                display_code = ("-" if is_leitung else "F") if roster and roster.status == "READY" else "·"
                style_classes = get_shift_style(slot1 if display_code != "·" else "-", False)
                is_manual, assignment_id = False, None
            is_approved_free_wish = display_code == "F" and (day, emp.id) in approved_free_wish_keys
            style_classes = get_shift_style(slot1, has_m, slot2, is_approved_free_wish)
            day_cells.append({
                "assignment_id": assignment_id,
                "employee_id": emp.id,
                "employee_name": emp.short_name,
                "slot1": slot1,
                "slot2": slot2,
                "has_m": has_m,
                "display_code": display_code,
                "style_classes": style_classes,
                "is_approved_free_wish": is_approved_free_wish,
                "is_manually_edited": is_manual,
                "is_available": is_available,
            })

        day_assignments = [shift for shift in assignments_by_date.get(day, []) if shift.employee_id in {employee.id for employee in employees}]
        uncovered_list = (
            compute_uncovered_for_day(tages_bedarfe.get(d_str, {}), day_assignments, global_settings)
            if not cards_only and roster is not None and day_assignments
            else []
        )

        days_rows.append({
            "date": day,
            "date_iso": d_str,
            "date_label": f"{weekday_short} {day.strftime('%d.%m.')}",
            "is_weekend": is_weekend,
            "is_sunday": day.weekday() == 6,
            "is_today": day == today,
            "cells": day_cells,
            "booking_guests": booking_cols["guests"],
            "booking_groups": booking_cols["groups"],
            "booking_info": booking_cols["info"],
            "has_bookings": bool(active_bookings),
            "bookings": [{"id": booking.id, "name": booking.custom_name, "edit_url": f"/verwaltung/buchungen/{booking.id}/bearbeiten/"} for booking in active_bookings],
            "group_changed": group_changed,
            "uncovered_list": uncovered_list,
            "uncovered_str": ", ".join(uncovered_list),
            "uncovered_items": [
                {
                    "label": item,
                    "code": item.split("x", 1)[-1] if "x" in item else item,
                    "request_units": range(int(item.split("x", 1)[0])) if "x" in item and item.split("x", 1)[0].isdigit() else (1,),
                }
                for item in uncovered_list
            ],
        })

        if current_profile is not None:
            mine = assignments_by_key.get((day, current_profile.id))
            if mine is not None:
                my_s1, my_s2, my_has_m = mine.slot1, mine.slot2, mine.has_m
                my_code, my_manual = mine.display_code, mine.is_manually_edited
            elif (day, current_profile.id) in approved_absences_by_key:
                absence_type = approved_absences_by_key[(day, current_profile.id)]
                my_s1, my_s2, my_has_m = absence_type, "-", False
                my_code = "kr" if absence_type == "KR" else absence_type
                my_manual = False
            else:
                is_leitung = current_profile.role_type == "LEITUNG"
                my_s1, my_s2, my_has_m, my_manual = ("-", "-", False, False) if is_leitung else ("F", "-", False, False)
                my_code = ("-" if is_leitung else "F") if roster is not None and roster.status == "READY" else "·"
            is_approved_free_wish = my_code == "F" and (day, current_profile.id) in approved_free_wish_keys
            shift_desc = describe_shift_for_employee(my_s1, my_s2, my_has_m, global_settings)
            if current_profile.role_type != "FERIE" or mine is not None or current_profile.is_available_on(day):
                my_days.append({
                    "date": day,
                    "date_label": f"{weekday_short}, {day.strftime('%d.%m.%Y')}",
                    "is_weekend": is_weekend,
                    "is_sunday": day.weekday() == 6,
                    "is_today": day == today,
                    "display_code": my_code,
                    "style_classes": get_shift_style(
                        "-" if my_code == "·" else my_s1,
                        my_has_m,
                        my_s2,
                        is_approved_free_wish,
                    ),
                    "is_approved_free_wish": is_approved_free_wish,
                    "is_manually_edited": my_manual,
                    "headline": shift_desc["headline"],
                    "details": shift_desc["details"],
                    "is_off": shift_desc["is_off"],
                    "booking_guests": booking_cols["guests"],
                    "booking_groups": booking_cols["groups"],
                    "booking_info": booking_cols["info"],
                })

    return {
        "employees": employees,
        "days_rows": days_rows,
        "my_days": my_days,
        "manual_edits_count": manual_edits_count,
        "has_existing_plan": has_existing_plan,
        "has_any_shifts": bool(assignments_by_key),
    }
