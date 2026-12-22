from collections import defaultdict
from datetime import timedelta

from apps.bookings.models import Booking
from apps.roster.models import DailyShiftAssignment
from apps.timekeeping.models import TimeEntry

GUEST_CODES = {"KL", "K", "FD", "S", "H", "HR", "HL"}
CATEGORY_CODES = {
    "küche": {"KL", "K"}, "frühdienst": {"FD"}, "spüler": {"S"},
    "haus": {"H", "HR", "HL"},
}


def _guest_fraction(shift):
    slots = [shift.slot1 or "-", shift.slot2 or "-"]
    guest_slots = [code for code in slots if code in GUEST_CODES]
    if not guest_slots:
        return 0
    if len(guest_slots) == 2:
        return 1
    # Ein Gastdienst plus freier Slot ist ein voller Zeitraum (z.B. K/-).
    if "-" in slots:
        return 1
    return 0.5


def booking_work_hours(booking):
    """Gestempelte Gäste-Arbeitszeit tageweise nach Dienst und Gästezahl zuordnen."""
    active = list(Booking.objects.filter(
        start_date__lte=booking.end_date, end_date__gte=booking.start_date, guest_count__gt=0,
    ).order_by("id"))
    date_start = booking.start_date
    date_end = booking.end_date
    days = (date_end - date_start).days + 1
    overlap_start = max(min((item.start_date for item in active), default=date_start), date_start)
    overlap_end = min(max((item.end_date for item in active), default=date_end), date_end)
    entries = TimeEntry.objects.filter(
        clock_in__date__range=(overlap_start, overlap_end), clock_out__isnull=False,
    ).select_related("employee").prefetch_related("breaks")
    shifts = DailyShiftAssignment.objects.filter(date__range=(overlap_start, overlap_end)).select_related("employee")
    shift_map = {(shift.date, shift.employee_id): shift for shift in shifts}
    by_day_employee = defaultdict(float)
    for entry in entries:
        by_day_employee[entry.clock_in.date(), entry.employee_id] += entry.hours_worked

    result = {"total": 0.0, **{key: 0.0 for key in CATEGORY_CODES}}
    for (day, employee_id), raw_hours in by_day_employee.items():
        day_bookings = [item for item in active if item.start_date <= day <= item.end_date and item.guest_count]
        guest_total = sum(item.guest_count for item in day_bookings)
        if not guest_total:
            continue
        shift = shift_map.get((day, employee_id))
        hours = raw_hours * (_guest_fraction(shift) if shift else 1)
        if not hours:
            continue
        codes = [code for code in (shift.slot1, shift.slot2) if shift and code in GUEST_CODES]
        areas = [key for key, values in CATEGORY_CODES.items() if any(code in values for code in codes)]
        share = booking.guest_count / guest_total if booking in day_bookings else 0
        result["total"] += hours * share
        if areas:
            for area in areas:
                result[area] += hours * share / len(areas)
    result = {key: round(value, 2) for key, value in result.items()}
    result["hours_per_guest"] = round(result["total"] / booking.guest_count, 2) if booking.guest_count else 0
    return result


def booking_work_hours_for_many(bookings):
    return {booking.pk: booking_work_hours(booking) for booking in bookings}


assert _guest_fraction(type("Shift", (), {"slot1": "K", "slot2": "-"})()) == 1
assert _guest_fraction(type("Shift", (), {"slot1": "H", "slot2": "P"})()) == 0.5
assert _guest_fraction(type("Shift", (), {"slot1": "P", "slot2": "-"})()) == 0
