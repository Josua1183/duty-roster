from datetime import timedelta

from django.utils import timezone

from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.common.services.solver_service import ermittle_tages_bedarfe
from apps.roster.services import compute_uncovered_for_day
from .models import AbsenceRequest, OpenShiftGap, ReplacementRequest


def close_sick_leave_gaps(employee, dates, *, restore=True):
    """Schließt Mitarbeiterlücken und stellt bei unbesetzten KR-Tagen die Originalschicht her."""
    dates = list(dates)
    gaps = OpenShiftGap.objects.filter(original_employee=employee, date__in=dates)
    now = timezone.now()
    for gap in gaps:
        assignment = DailyShiftAssignment.objects.filter(
            roster=gap.roster, employee=employee, date=gap.date, slot1="KR"
        ).first()
        if restore and gap.status == OpenShiftGap.STATUS_OPEN and assignment:
            assignment.slot1 = gap.missing_slot1
            assignment.slot2 = gap.missing_slot2
            assignment.has_m = gap.missing_m
            assignment.is_manually_edited = False
            assignment.save(update_fields=["slot1", "slot2", "has_m", "is_manually_edited"])
        if gap.status != OpenShiftGap.STATUS_CLOSED:
            gap.status, gap.closed_at = OpenShiftGap.STATUS_CLOSED, now
            gap.save(update_fields=["status", "closed_at"])
        gap.requests.filter(status=ReplacementRequest.STATUS_PENDING).update(
            status=ReplacementRequest.STATUS_EXPIRED, responded_at=now
        )


def close_roster_gaps(roster):
    now = timezone.now()
    gaps = OpenShiftGap.objects.filter(roster=roster)
    gaps.update(status=OpenShiftGap.STATUS_CLOSED, closed_at=now)
    ReplacementRequest.objects.filter(gap__in=gaps, status=ReplacementRequest.STATUS_PENDING).update(
        status=ReplacementRequest.STATUS_EXPIRED, responded_at=now
    )


def cleanup_orphaned_open_gaps(roster=None):
    """Schließt offene Lücken ohne KR-Zuweisung und ohne aktive genehmigte KR-Meldung."""
    gaps = OpenShiftGap.objects.filter(status=OpenShiftGap.STATUS_OPEN)
    if roster is not None:
        gaps = gaps.filter(roster=roster)
    now = timezone.now()
    from apps.bookings.models import Booking


    for gap in gaps.select_related("roster"):
        if gap.source_type == "UNCOVERED":
            bookings = list(Booking.objects.filter(start_date__lte=gap.date + timedelta(days=2), end_date__gte=gap.date - timedelta(days=3)).select_related("group_profile"))
            demands, _ = ermittle_tages_bedarfe([gap.date], bookings)
            shifts = list(DailyShiftAssignment.objects.filter(roster=gap.roster, date=gap.date))
            open_codes = compute_uncovered_for_day(demands.get(gap.date.isoformat(), {}), shifts)
            gap_codes = [gap.missing_slot1, gap.missing_slot2]
            if gap.missing_m:
                gap_codes.append("M")
            if not any(code in open_codes or any(item.endswith("x" + code) for item in open_codes) for code in gap_codes if code not in ("", "-")):
                gap.status, gap.closed_at = OpenShiftGap.STATUS_CLOSED, now
                gap.save(update_fields=["status", "closed_at"])
                gap.requests.filter(status=ReplacementRequest.STATUS_PENDING).update(status=ReplacementRequest.STATUS_EXPIRED, responded_at=now)
            continue
        has_kr_shift = DailyShiftAssignment.objects.filter(
            roster=gap.roster, date=gap.date, employee=gap.original_employee, slot1="KR"
        ).exists()
        has_kr_absence = AbsenceRequest.objects.filter(
            employee=gap.original_employee, absence_type="KR", status="APPROVED",
            start_date__lte=gap.date, end_date__gte=gap.date,
        ).exists()
        if not has_kr_shift and not has_kr_absence:
            gap.status, gap.closed_at = OpenShiftGap.STATUS_CLOSED, now
            gap.save(update_fields=["status", "closed_at"])
            gap.requests.filter(status=ReplacementRequest.STATUS_PENDING).update(
                status=ReplacementRequest.STATUS_EXPIRED, responded_at=now
            )


def _absence_dates(absence):
    current = absence.start_date
    while current <= absence.end_date:
        yield current
        current += timedelta(days=1)


def close_absence_gaps(absence):
    if absence.absence_type == "KR":
        close_sick_leave_gaps(absence.employee, _absence_dates(absence))


def sync_manual_sick_leave(roster, employee, target_date, previous):
    """Sichert die vorherige Arbeitsschicht als Lücke, bevor eine Zelle auf KR wechselt."""
    if previous is None or previous.slot1 in ("F", "-", "U", "KR", "SC", "P"):
        return
    OpenShiftGap.objects.get_or_create(
        roster=roster, original_employee=employee, date=target_date,
        defaults={"missing_slot1": previous.slot1, "missing_slot2": previous.slot2, "missing_m": previous.has_m},
    )



def sync_absence_dates(absence, dates, *, force_remove=False):
    """Synchronisiert nur explizit angegebene Tage einer Abwesenheit."""
    for current in dates:
        roster = MonthlyRoster.objects.filter(year=current.year, month=current.month).first()
        if roster is None:
            continue
        if not force_remove and absence.status == "APPROVED":
            previous = DailyShiftAssignment.objects.filter(roster=roster, employee=absence.employee, date=current).first()
            if absence.absence_type == "KR":
                sync_manual_sick_leave(roster, absence.employee, current, previous)
            DailyShiftAssignment.objects.update_or_create(
                roster=roster, employee=absence.employee, date=current,
                defaults={"slot1": absence.absence_type, "slot2": "-", "has_m": False, "is_manually_edited": True},
            )
            continue
        other = AbsenceRequest.objects.filter(
            employee=absence.employee, status="APPROVED", start_date__lte=current, end_date__gte=current,
        ).exclude(pk=absence.pk).first()
        existing = DailyShiftAssignment.objects.filter(roster=roster, employee=absence.employee, date=current).first()
        if other:
            DailyShiftAssignment.objects.update_or_create(
                roster=roster, employee=absence.employee, date=current,
                defaults={"slot1": other.absence_type, "slot2": "-", "has_m": False, "is_manually_edited": True},
            )
        elif existing and existing.slot1 == absence.absence_type:
            if absence.absence_type == "KR":
                close_sick_leave_gaps(absence.employee, [current])
                existing.refresh_from_db()
            if existing.slot1 == "KR":
                existing.slot1, existing.slot2, existing.has_m = "F", "-", False
                existing.is_manually_edited = False
                existing.save(update_fields=["slot1", "slot2", "has_m", "is_manually_edited"])
            elif roster.status == "EMPTY":
                existing.delete()


def sync_absence_to_roster(absence: AbsenceRequest, force_remove: bool = False) -> None:
    if absence.absence_type == "KR":
        sync_absence_dates(absence, _absence_dates(absence), force_remove=force_remove)
        return
    """Überträgt genehmigte Abwesenheiten direkt in bereits vorhandene Monatspläne."""
    if not absence.start_date or not absence.end_date or absence.end_date < absence.start_date:
        return

    rosters_by_month = {}
    cur = absence.start_date
    while cur <= absence.end_date:
        ym = (cur.year, cur.month)
        if ym not in rosters_by_month:
            rosters_by_month[ym] = MonthlyRoster.objects.filter(year=cur.year, month=cur.month).first()
        roster = rosters_by_month[ym]

        if roster is not None:
            if not force_remove and absence.status == "APPROVED":
                DailyShiftAssignment.objects.update_or_create(
                    roster=roster,
                    employee=absence.employee,
                    date=cur,
                    defaults={
                        "slot1": absence.absence_type,
                        "slot2": "-",
                        "has_m": False,
                        "is_manually_edited": True,
                    },
                )
            else:
                other = (
                    AbsenceRequest.objects.filter(
                        employee=absence.employee,
                        status="APPROVED",
                        start_date__lte=cur,
                        end_date__gte=cur,
                    )
                    .exclude(pk=absence.pk)
                    .first()
                )
                existing = DailyShiftAssignment.objects.filter(
                    roster=roster, employee=absence.employee, date=cur
                ).first()
                if other is not None:
                    DailyShiftAssignment.objects.update_or_create(
                        roster=roster,
                        employee=absence.employee,
                        date=cur,
                        defaults={
                            "slot1": other.absence_type,
                            "slot2": "-",
                            "has_m": False,
                            "is_manually_edited": True,
                        },
                    )
                elif existing is not None and existing.slot1 == absence.absence_type and existing.slot2 in ("-", "", absence.absence_type):
                    if roster.status == "EMPTY":
                        existing.delete()
                    else:
                        existing.slot1 = "F"
                        existing.slot2 = "-"
                        existing.has_m = False
                        existing.is_manually_edited = False
                        existing.save(update_fields=["slot1", "slot2", "has_m", "is_manually_edited"])
        cur += timedelta(days=1)


def sync_manual_absence_from_roster(employee, target_date, new_slot1: str) -> None:
    """
    Hält direkt im Dienstplan eingetragene Abwesenheiten mit der Abwesenheitsliste synchron.
    """
    if new_slot1 in ("U", "SC", "KR"):
        manual_absences = AbsenceRequest.objects.filter(
            employee=employee,
            status="APPROVED",
            reason="Direkt im Dienstplan eingetragen",
            start_date__lte=target_date,
            end_date__gte=target_date,
        )
        if new_slot1 != "KR" and manual_absences.filter(absence_type="KR").exists():
            close_sick_leave_gaps(employee, [target_date], restore=False)
        _remove_manual_absence_date(employee, target_date, exclude_type=new_slot1)

        already_exists = AbsenceRequest.objects.filter(
            employee=employee,
            status="APPROVED",
            absence_type=new_slot1,
            start_date__lte=target_date,
            end_date__gte=target_date,
        ).exists()
        if not already_exists:
            AbsenceRequest.objects.create(
                employee=employee,
                absence_type=new_slot1,
                start_date=target_date,
                end_date=target_date,
                status="APPROVED",
                reason="Direkt im Dienstplan eingetragen",
                acknowledged_by_staff=new_slot1 == "KR",
            )
        if AbsenceRequest.objects.filter(
            employee=employee, status="APPROVED", absence_type=new_slot1,
            reason="Direkt im Dienstplan eingetragen",
            start_date__lte=target_date, end_date__gte=target_date,
        ).exists():
            _merge_manual_absences(employee, target_date, new_slot1)
    else:
        close_sick_leave_gaps(employee, [target_date], restore=False)
        _remove_manual_absence_date(employee, target_date)


def _remove_manual_absence_date(employee, target_date, *, exclude_type=None):
    absences = AbsenceRequest.objects.filter(
        employee=employee,
        status="APPROVED",
        reason="Direkt im Dienstplan eingetragen",
        start_date__lte=target_date,
        end_date__gte=target_date,
    )
    if exclude_type:
        absences = absences.exclude(absence_type=exclude_type)
    for absence in absences:
        if absence.start_date < target_date and absence.end_date > target_date:
            AbsenceRequest.objects.create(
                employee=absence.employee,
                absence_type=absence.absence_type,
                start_date=target_date + timedelta(days=1),
                end_date=absence.end_date,
                status=absence.status,
                reason=absence.reason,
                acknowledged_by_staff=absence.acknowledged_by_staff,
            )
            absence.end_date = target_date - timedelta(days=1)
            absence.save(update_fields=["end_date"])
        elif absence.start_date < target_date:
            absence.end_date = target_date - timedelta(days=1)
            absence.save(update_fields=["end_date"])
        elif absence.end_date > target_date:
            absence.start_date = target_date + timedelta(days=1)
            absence.save(update_fields=["start_date"])
        else:
            absence.delete()


def _merge_manual_absences(employee, target_date, absence_type):
    absences = list(AbsenceRequest.objects.filter(
        employee=employee,
        status="APPROVED",
        absence_type=absence_type,
        reason="Direkt im Dienstplan eingetragen",
    ).order_by("start_date", "id"))
    connected = []
    start_date = end_date = target_date
    while True:
        adjacent = [
            absence for absence in absences
            if absence not in connected
            and absence.start_date <= end_date + timedelta(days=1)
            and absence.end_date >= start_date - timedelta(days=1)
        ]
        if not adjacent:
            break
        connected.extend(adjacent)
        start_date = min(start_date, *(absence.start_date for absence in adjacent))
        end_date = max(end_date, *(absence.end_date for absence in adjacent))

    if not connected:
        return
    keeper = connected[0]
    keeper.start_date = start_date
    keeper.end_date = end_date
    update_fields = ["start_date", "end_date"]
    if absence_type == "KR" and not keeper.acknowledged_by_staff:
        keeper.acknowledged_by_staff = True
        update_fields.append("acknowledged_by_staff")
    keeper.save(update_fields=update_fields)
    AbsenceRequest.objects.filter(pk__in=[absence.pk for absence in connected[1:]]).delete()
