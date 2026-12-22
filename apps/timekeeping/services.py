from calendar import monthrange
from datetime import date
from decimal import Decimal

from apps.absences.models import AbsenceRequest
from apps.common.models import GlobalSettings
from .models import TimeEntry


PAID_ABSENCES = ("U", "KR", "SC")


def month_summary(employee, year, month):
    start = date(year, month, 1)
    end = date(year, month, monthrange(year, month)[1])
    effective_start_date = employee.employment_start_date
    if effective_start_date is None:
        effective_start_date = GlobalSettings.load().timekeeping_start_date
    weekdays = [
        date(year, month, day)
        for day in range(1, end.day + 1)
        if date(year, month, day).weekday() < 5
        and (effective_start_date is None or date(year, month, day) >= effective_start_date)
        and (employee.employment_end_date is None or date(year, month, day) <= employee.employment_end_date)
    ]
    daily_hours_by_day = {
        day: employee.get_weekly_hours_on(day) / Decimal("5")
        for day in weekdays
    }
    credit_days = {"U": set(), "KR": set(), "SC": set()}
    for absence in AbsenceRequest.objects.filter(employee=employee, status="APPROVED", absence_type__in=PAID_ABSENCES,
            start_date__lte=end, end_date__gte=start):
        day = max(start, absence.start_date)
        last = min(end, absence.end_date)
        while day <= last:
            if day.weekday() < 5 and day in weekdays:
                credit_days[absence.absence_type].add(day)
            day = date.fromordinal(day.toordinal() + 1)
    credits = sum(
        (sum((daily_hours_by_day[day] for day in days), Decimal("0")) for days in credit_days.values()),
        Decimal("0"),
    )
    stamped_start = max(start, effective_start_date) if effective_start_date else start
    stamped_end = min(end, employee.employment_end_date) if employee.employment_end_date else end
    stamped = sum((Decimal(str(entry.hours_worked)) for entry in TimeEntry.objects.filter(
        employee=employee, clock_in__date__gte=stamped_start, clock_in__date__lte=stamped_end)), Decimal("0"))
    outside_employment = bool(
        (effective_start_date and effective_start_date > end)
        or (employee.employment_end_date and employee.employment_end_date < start)
    )
    if not weekdays:
        target = Decimal("0")
    elif employee.weekly_hours > 0 or getattr(employee, "_weekly_hours_changes_cache", []):
        target = sum(daily_hours_by_day.values(), Decimal("0"))
    else:
        target = None
    vacation = len(credit_days["U"])
    return {"stamped": stamped, "credit": credits, "worked": stamped + credits, "target": target,
            "balance": Decimal("0") if outside_employment else stamped + credits - target if target is not None else None,
            "outside_employment": outside_employment,
            "vacation": vacation, "sick": len(credit_days["KR"]), "school": len(credit_days["SC"])}


def year_summary(employee, year):
    months = [month_summary(employee, year, month) for month in range(1, 13)]
    totals = {key: sum((row[key] or Decimal("0") for row in months), Decimal("0"))
              for key in ("stamped", "credit", "worked", "vacation", "sick", "school")}
    totals["target"] = sum((row["target"] or Decimal("0") for row in months), Decimal("0"))
    totals["balance"] = (
        sum((row["balance"] or Decimal("0") for row in months), Decimal("0"))
        if any(row["target"] is not None for row in months) else None
    )
    totals["remaining_vacation"] = employee.annual_vacation_days - totals["vacation"]
    return months, totals


def year_to_date_balance(employee, year, through_month):
    months = [month_summary(employee, year, month) for month in range(1, through_month + 1)]
    if not any(row["target"] is not None for row in months):
        return None
    return sum((row["balance"] or Decimal("0") for row in months), Decimal("0"))
