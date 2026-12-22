import calendar
import datetime
import json
import logging
import threading
from datetime import timedelta

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.db import connections, transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.absences.forms import AbsenceForm, EmployeeAbsenceForm
from apps.absences.models import AbsenceRequest, OpenShiftGap, WishBlock
from apps.absences.services import close_roster_gaps, close_sick_leave_gaps, cleanup_orphaned_open_gaps, sync_manual_absence_from_roster, sync_manual_sick_leave
from apps.bookings.models import Booking
from apps.common.models import GlobalSettings
from apps.common.services.solver_service import berechne_monatsplan_in_db, ermittle_tages_bedarfe
from apps.common.context_processors import is_simple_mode_user
from apps.users.models import EmployeeProfile
from .models import DailyShiftAssignment, MonthlyRoster
from .services import (
    GERMAN_MONTHS, VALID_SLOT_CODES, build_monthly_roster_data,
    compute_uncovered_for_day, get_slot_choices, get_shift_style, get_task_legend,
)

logger = logging.getLogger(__name__)


def _run_solver_background(year: int, month: int, preserve_manual: bool = False):
    try:
        berechne_monatsplan_in_db(year, month, preserve_manual=preserve_manual)
    except Exception as exc:
        logger.exception("Unerwarteter Fehler bei Berechnung %s/%s", month, year)
        MonthlyRoster.objects.filter(year=year, month=month).update(
            status="FAILED", error_message=f"Systemfehler: {exc}"
        )
    finally:
        connections.close_all()


def _is_approved_free_wish(employee_id: int, target_date: datetime.date, display_code: str) -> bool:
    return display_code == "F" and AbsenceRequest.objects.filter(
        employee_id=employee_id,
        absence_type="F",
        status="APPROVED",
        start_date__lte=target_date,
        end_date__gte=target_date,
    ).exists()


@login_required
def monatsplan_aktuell(request):
    today = timezone.localdate()
    return redirect("monatsplan_ansicht", year=today.year, month=today.month)


@login_required
def monatsplan_ansicht(request, year: int, month: int):
    if month < 1 or month > 12 or year < 2000 or year > 2100:
        raise Http404("Ungültiger Zeitraum.")
    today = timezone.localdate()
    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    roster = MonthlyRoster.objects.filter(year=year, month=month).first()
    if roster:
        cleanup_orphaned_open_gaps(roster)
    view_mode = request.GET.get("view")
    current_profile = getattr(request.user, "profile", None)
    simple_mode = is_simple_mode_user(request.user)
    is_ferie = bool(current_profile and current_profile.role_type == "FERIE" and not request.user.is_staff)
    if is_ferie or simple_mode:
        view_mode = "cards"
    elif view_mode not in ("table", "cards"):
        view_mode = "table" if request.user.is_staff else "cards"
    has_real_ferie_shift = bool(
        is_ferie and roster and DailyShiftAssignment.objects.filter(roster=roster, employee=current_profile)
        .exclude(slot1__in=("", "F", "-")).exists()
    )
    if is_ferie and not has_real_ferie_shift and roster:
        has_real_ferie_shift = DailyShiftAssignment.objects.filter(
            roster=roster, employee=current_profile, has_m=True,
        ).exists()
    is_visible = request.user.is_staff or bool(roster and roster.is_published and roster.status != "CALCULATING")
    if is_ferie:
        is_visible = bool(is_visible and has_real_ferie_shift)
    no_ferie_assignment = is_ferie and not has_real_ferie_shift
    data = {"employees": [], "days_rows": [], "my_days": [], "manual_edits_count": 0, "has_existing_plan": False}
    if is_visible:
        data = build_monthly_roster_data(
            year, month, roster, current_profile, today,
            cards_only=view_mode == "cards" or simple_mode,
        )
    from apps.absences.models import OpenShiftGap
    data["open_gaps"] = list(OpenShiftGap.objects.filter(roster=roster, status=OpenShiftGap.STATUS_OPEN, source_type="KR").select_related("original_employee")) if request.user.is_staff and roster else []
    data["uncovered_gaps"] = list(OpenShiftGap.objects.filter(roster=roster, status=OpenShiftGap.STATUS_OPEN, source_type="UNCOVERED").prefetch_related("requests")) if request.user.is_staff and roster else []

    first_day = datetime.date(year, month, 1)
    last_day = datetime.date(year, month, calendar.monthrange(year, month)[1])
    if request.user.is_staff:
        month_absences = (
            AbsenceRequest.objects.filter(
                Q(status="PENDING") | Q(start_date__lte=last_day, end_date__gte=first_day)
            )
            .exclude(absence_type="KR")
            .select_related("employee")
            .annotate(
                status_order=Case(
                    When(status="PENDING", then=Value(0)),
                    When(status="APPROVED", then=Value(1)),
                    default=Value(2),
                    output_field=IntegerField(),
                )
            )
            .order_by("status_order", "start_date", "id")
        )
        absence_quick_form = AbsenceForm(
            direct_approved=True,
            initial={"start_date": first_day.isoformat(), "end_date": first_day.isoformat()},
        )
    else:
        if current_profile is not None:
            month_absences = AbsenceRequest.objects.filter(
                employee=current_profile,
            ).filter(
                Q(status="PENDING") | Q(start_date__lte=last_day, end_date__gte=first_day)
            ).exclude(absence_type="KR").order_by("-start_date", "-id")
        else:
            month_absences = AbsenceRequest.objects.none()
        absence_quick_form = EmployeeAbsenceForm(
            user=request.user,
            initial={"start_date": first_day.isoformat(), "end_date": first_day.isoformat()},
        )

    global_settings = GlobalSettings.load()
    slot1_choices, slot2_choices = get_slot_choices(global_settings)
    context = {
        "year": year, "month": month, "month_name": GERMAN_MONTHS[month],
        "is_ferie": is_ferie, "no_ferie_assignment": no_ferie_assignment,
        "prev_year": prev_year, "prev_month": prev_month, "prev_month_name": GERMAN_MONTHS[prev_month],
        "next_year": next_year, "next_month": next_month, "next_month_name": GERMAN_MONTHS[next_month],
        "roster": roster, "is_visible": is_visible, "view_mode": view_mode,
        "current_profile": current_profile, "slot1_choices": slot1_choices,
        "slot2_choices": slot2_choices, "task_legend": get_task_legend(global_settings),
        "month_absences": month_absences,
        "absence_quick_form": absence_quick_form,
        "wish_blocks": WishBlock.objects.filter(end_date__gte=today),
        **data,
    }
    if simple_mode:
        context["simple_shifts"] = [
            day for day in data["my_days"]
            if not day["is_off"] and day["display_code"] not in {"F", "-", "·"}
        ]
    template = "roster/simple_month.html" if simple_mode else "roster/monatsplan.html"
    return render(request, template, context)


@staff_member_required
def roster_table_refresh(request, year: int, month: int):
    """Return the current roster markup for the staff quick-booking refresh."""
    return monatsplan_ansicht(request, year, month)


@staff_member_required
@require_POST
def trigger_solver_view(request, year: int, month: int):
    if month < 1 or month > 12 or year < 2000 or year > 2100:
        raise Http404("Ungültiger Zeitraum.")
    preserve_manual = request.POST.get("preserve_manual", "1") in ("1", "true", "on")
    roster, _ = MonthlyRoster.objects.get_or_create(year=year, month=month)
    if roster.status != "CALCULATING":
        roster.status, roster.error_message = "CALCULATING", ""
        roster.save(update_fields=["status", "error_message"])
        threading.Thread(target=_run_solver_background, args=(year, month, preserve_manual), daemon=True).start()
    return redirect("monatsplan_ansicht", year=year, month=month)


@staff_member_required
@require_POST
def clear_roster_view(request, year: int, month: int):
    """Leert alle Schichtzuweisungen eines Monats, lässt Wünsche und Abwesenheiten aus der Wunschtabelle intakt."""
    if month < 1 or month > 12 or year < 2000 or year > 2100:
        raise Http404("Ungültiger Zeitraum.")

    roster = MonthlyRoster.objects.filter(year=year, month=month).first()
    if roster and roster.status == "CALCULATING":
        messages.error(request, "Der Plan wird gerade berechnet. Bitte warte, bis die Berechnung abgeschlossen ist.")
        return redirect("monatsplan_ansicht", year=year, month=month)

    first_day = datetime.date(year, month, 1)
    last_day = datetime.date(year, month, calendar.monthrange(year, month)[1])

    deleted_count = 0
    with transaction.atomic():
        if roster is not None:
            deleted_count, _ = DailyShiftAssignment.objects.filter(roster=roster).delete()
            close_roster_gaps(roster)
            roster.status = "EMPTY"
            roster.error_message = ""
            roster.is_published = False
            roster.save(update_fields=["status", "error_message", "is_published"])
        AbsenceRequest.objects.filter(
            start_date__gte=first_day,
            end_date__lte=last_day,
            reason="Direkt im Dienstplan eingetragen",
        ).delete()

    messages.success(
        request,
        f"Der Dienstplan {GERMAN_MONTHS[month]} {year} wurde komplett geleert ({deleted_count} Einträge entfernt).",
    )
    return redirect("monatsplan_ansicht", year=year, month=month)


@staff_member_required
@require_POST
def toggle_publish_view(request, year: int, month: int):
    roster = get_object_or_404(MonthlyRoster, year=year, month=month)
    was_published = roster.is_published
    roster.is_published = not was_published
    should_notify = False
    if roster.is_published and roster.published_notified_at is None:
        should_notify = MonthlyRoster.objects.filter(
            pk=roster.pk, published_notified_at__isnull=True,
        ).update(published_notified_at=timezone.now()) == 1
        if should_notify:
            roster.published_notified_at = timezone.now()
    roster.save(update_fields=["is_published"])
    if should_notify:
        from apps.common.notifications import notify_roster_published
        notify_roster_published(roster, triggered_by_user=request.user)
    state = "ist jetzt veröffentlicht" if roster.is_published else "wurde versteckt"
    messages.success(request, f"Der Dienstplan {GERMAN_MONTHS[month]} {year} {state}.")
    return redirect("monatsplan_ansicht", year=year, month=month)


@staff_member_required
def roster_status_api(request, year: int, month: int):
    roster = get_object_or_404(MonthlyRoster, year=year, month=month)
    return JsonResponse({"status": roster.status, "error_message": roster.error_message})


@staff_member_required
@require_POST
def bulk_save_shifts_api(request, year: int, month: int):
    try:
        payload = json.loads(request.body.decode("utf-8"))
        shifts = payload.get("shifts")
        slot1 = (payload.get("slot1") or "").strip()
        slot2 = (payload.get("slot2") or "-").strip()
        has_m = bool(payload.get("has_m"))
        if not isinstance(shifts, list) or not shifts or len(shifts) > 500:
            raise ValueError
    except (ValueError, TypeError, UnicodeDecodeError, AttributeError):
        return JsonResponse({"ok": False, "error": "Ungültige JSON-Daten oder Auswahl."}, status=400)

    if slot1.lower() == "kr":
        slot1 = "KR"
    if slot2.lower() == "kr":
        slot2 = "KR"
    if slot1 not in VALID_SLOT_CODES or slot2 not in VALID_SLOT_CODES:
        return JsonResponse({"ok": False, "error": "Schichtkürzel ungültig."}, status=400)
    if slot1 in ("U", "SC", "KR"):
        slot2, has_m = "-", False
    elif slot1 in ("F", "-") and slot2 in ("F", "-", ""):
        slot2, has_m = "-", False

    parsed = []
    try:
        for item in shifts:
            target_date = datetime.date.fromisoformat(str(item.get("date", "")))
            employee_id = int(item.get("employee_id"))
            if target_date.year != year or target_date.month != month:
                raise ValueError
            parsed.append((target_date, employee_id))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({"ok": False, "error": "Ungültiges Datum oder Mitarbeitende in der Auswahl."}, status=400)

    if len(set(parsed)) != len(parsed):
        return JsonResponse({"ok": False, "error": "Die Auswahl enthält doppelte Felder."}, status=400)

    employees = {employee.id: employee for employee in EmployeeProfile.objects.filter(id__in={emp_id for _, emp_id in parsed})}
    if any(employee.role_type == "FERIE" and slot1 not in ("F", "-", "U", "KR") and not employee.is_available_on(target_date)
           for target_date, employee_id in parsed for employee in [employees.get(employee_id)] if employee is not None):
        return JsonResponse({"ok": False, "error": "Ferienhelfer können außerhalb ihrer eingetragenen Anwesenheit nicht eingeplant werden."}, status=400)
    if len(employees) != len({emp_id for _, emp_id in parsed}):
        return JsonResponse({"ok": False, "error": "Mitarbeiter nicht gefunden."}, status=400)

    roster, _ = MonthlyRoster.objects.get_or_create(year=year, month=month)
    with transaction.atomic():
        results = []
        for target_date, employee_id in parsed:
            employee = employees[employee_id]
            previous = DailyShiftAssignment.objects.filter(roster=roster, employee=employee, date=target_date).first()
            if previous and previous.slot1 == "KR" and slot1 != "KR":
                close_sick_leave_gaps(employee, [target_date], restore=False)
            if slot1 == "KR":
                sync_manual_sick_leave(roster, employee, target_date, previous)
            assignment, _ = DailyShiftAssignment.objects.update_or_create(
                roster=roster,
                employee=employee,
                date=target_date,
                defaults={"slot1": slot1, "slot2": slot2, "has_m": has_m, "is_manually_edited": True},
            )
            sync_manual_absence_from_roster(employee, target_date, slot1)
            bookings = list(Booking.objects.filter(
                start_date__lte=target_date + timedelta(days=2),
                end_date__gte=target_date - timedelta(days=3),
            ).select_related("group_profile"))
            needs, _ = ermittle_tages_bedarfe([target_date], bookings)
            assignments = list(DailyShiftAssignment.objects.filter(roster=roster, date=target_date))
            uncovered = compute_uncovered_for_day(needs.get(target_date.strftime("%Y-%m-%d"), {}), assignments)
            approved_free_wish = _is_approved_free_wish(employee_id, target_date, assignment.display_code)
            results.append({"date": target_date.isoformat(), "employee_id": employee_id, "slot1": assignment.slot1,
                            "slot2": assignment.slot2, "has_m": assignment.has_m, "display_code": assignment.display_code,
                            "style_classes": get_shift_style(assignment.slot1, assignment.has_m, assignment.slot2, approved_free_wish),
                            "is_approved_free_wish": approved_free_wish,
                            "is_manually_edited": True, "uncovered_str": ", ".join(uncovered)})
    return JsonResponse({"ok": True, "shifts": results})


@staff_member_required
@require_POST
def save_shift_api(request, year: int, month: int):
    try:
        payload = json.loads(request.body.decode("utf-8"))
        target_date = datetime.date.fromisoformat(str(payload.get("date", "")))
        employee_id = int(payload.get("employee_id"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Ungültige JSON-Daten."}, status=400)
    slot1 = (payload.get("slot1") or "").strip()
    slot2 = (payload.get("slot2") or "-").strip()
    if slot1.lower() == "kr": slot1 = "KR"
    if slot2.lower() == "kr": slot2 = "KR"
    if month != target_date.month or year != target_date.year or slot1 not in VALID_SLOT_CODES or slot2 not in VALID_SLOT_CODES:
        return JsonResponse({"ok": False, "error": "Datum oder Schichtkürzel ungültig."}, status=400)
    employee = get_object_or_404(EmployeeProfile, id=employee_id)
    if employee.role_type == "FERIE" and slot1 not in ("F", "-", "U", "KR") and not employee.is_available_on(target_date):
        return JsonResponse({"ok": False, "error": "Ferienhelfer können außerhalb ihrer eingetragenen Anwesenheit nicht eingeplant werden."}, status=400)
    roster, _ = MonthlyRoster.objects.get_or_create(year=year, month=month)
    if slot1 in ("U", "SC", "KR"):
        slot2 = "-"
        has_m = False
    elif slot1 in ("F", "-") and slot2 in ("F", "-", ""):
        slot2 = "-"
        has_m = False
    else:
        has_m = bool(payload.get("has_m"))
    with transaction.atomic():
        previous = DailyShiftAssignment.objects.filter(roster=roster, employee=employee, date=target_date).first()
        if slot1 == "KR":
            sync_manual_sick_leave(roster, employee, target_date, previous)
        if previous and previous.slot1 == "KR" and slot1 != "KR":
            close_sick_leave_gaps(employee, [target_date], restore=False)
        assignment, _ = DailyShiftAssignment.objects.update_or_create(
            roster=roster, employee=employee, date=target_date,
            defaults={"slot1": slot1, "slot2": slot2, "has_m": has_m, "is_manually_edited": True},
        )
        sync_manual_absence_from_roster(employee, target_date, slot1)
    bookings = list(Booking.objects.filter(start_date__lte=target_date + timedelta(days=2), end_date__gte=target_date - timedelta(days=3)).select_related("group_profile"))
    needs, _ = ermittle_tages_bedarfe([target_date], bookings)
    assignments = list(DailyShiftAssignment.objects.filter(roster=roster, date=target_date))
    uncovered = compute_uncovered_for_day(needs.get(target_date.strftime("%Y-%m-%d"), {}), assignments)
    approved_free_wish = _is_approved_free_wish(employee.id, target_date, assignment.display_code)
    return JsonResponse({
        "ok": True,
        "assignment_id": assignment.id,
        "employee_id": employee.id,
        "date": target_date.isoformat(),
        "slot1": assignment.slot1,
        "slot2": assignment.slot2,
        "has_m": assignment.has_m,
        "display_code": assignment.display_code,
        "style_classes": get_shift_style(assignment.slot1, assignment.has_m, assignment.slot2, approved_free_wish),
        "is_approved_free_wish": approved_free_wish,
        "is_manually_edited": True,
        "uncovered_str": ", ".join(uncovered),
    })


def _resolve_shift_state(roster, employee, target_date):
    existing = DailyShiftAssignment.objects.filter(roster=roster, employee=employee, date=target_date).first()
    if existing is not None:
        return existing.slot1, existing.slot2, existing.has_m
    ab = AbsenceRequest.objects.filter(
        employee=employee,
        status="APPROVED",
        start_date__lte=target_date,
        end_date__gte=target_date,
    ).first()
    if ab is not None:
        return ab.absence_type, "-", False
    return "F", "-", False


@staff_member_required
@require_POST
def swap_shift_api(request, year: int, month: int):
    try:
        payload = json.loads(request.body.decode("utf-8"))
        target_date = datetime.date.fromisoformat(str(payload.get("date", "")))
        source_emp_id = int(payload.get("source_employee_id"))
        target_emp_id = int(payload.get("target_employee_id"))
        source_manual = payload.get("source_manual")
        target_manual = payload.get("target_manual")
        if source_manual is not None and not isinstance(source_manual, bool):
            raise ValueError
        if target_manual is not None and not isinstance(target_manual, bool):
            raise ValueError

    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Ungültige JSON-Daten."}, status=400)

    if target_date.year != year or target_date.month != month or source_emp_id == target_emp_id:
        return JsonResponse({"ok": False, "error": "Ungültiger Tausch."}, status=400)

    source_emp = get_object_or_404(EmployeeProfile, id=source_emp_id)
    target_emp = get_object_or_404(EmployeeProfile, id=target_emp_id)
    roster, _ = MonthlyRoster.objects.get_or_create(year=year, month=month)
    source_state = _resolve_shift_state(roster, source_emp, target_date)
    target_state = _resolve_shift_state(roster, target_emp, target_date)
    if (source_emp.role_type == "FERIE" and target_state[0] not in ("F", "-", "U", "KR") and not source_emp.is_available_on(target_date)) or (target_emp.role_type == "FERIE" and source_state[0] not in ("F", "-", "U", "KR") and not target_emp.is_available_on(target_date)):
        return JsonResponse({"ok": False, "error": "Ferienhelfer können außerhalb ihrer eingetragenen Anwesenheit nicht eingeplant werden."}, status=400)

    with transaction.atomic():
        src_s1, src_s2, src_hm = _resolve_shift_state(roster, source_emp, target_date)
        tgt_s1, tgt_s2, tgt_hm = _resolve_shift_state(roster, target_emp, target_date)
        src_existing = DailyShiftAssignment.objects.filter(roster=roster, employee=source_emp, date=target_date).first()
        tgt_existing = DailyShiftAssignment.objects.filter(roster=roster, employee=target_emp, date=target_date).first()
        prev_source_manual = src_existing.is_manually_edited if src_existing else False
        prev_target_manual = tgt_existing.is_manually_edited if tgt_existing else False
        restoring_manual = source_manual is not None or target_manual is not None
        next_source_manual = (prev_source_manual if source_manual is None else source_manual) if restoring_manual else True
        next_target_manual = (prev_target_manual if target_manual is None else target_manual) if restoring_manual else True

        if src_existing and src_existing.slot1 == "KR" and tgt_s1 != "KR":
            close_sick_leave_gaps(source_emp, [target_date], restore=False)
        if tgt_existing and tgt_existing.slot1 == "KR" and src_s1 != "KR":
            close_sick_leave_gaps(target_emp, [target_date], restore=False)
        if tgt_s1 == "KR":
            sync_manual_sick_leave(roster, source_emp, target_date, src_existing)
        if src_s1 == "KR":
            sync_manual_sick_leave(roster, target_emp, target_date, tgt_existing)

        src_assignment, _ = DailyShiftAssignment.objects.update_or_create(
            roster=roster,
            employee=source_emp,
            date=target_date,
            defaults={"slot1": tgt_s1, "slot2": tgt_s2, "has_m": tgt_hm, "is_manually_edited": next_source_manual},
        )
        tgt_assignment, _ = DailyShiftAssignment.objects.update_or_create(
            roster=roster,
            employee=target_emp,
            date=target_date,
            defaults={"slot1": src_s1, "slot2": src_s2, "has_m": src_hm, "is_manually_edited": next_target_manual},
        )

    bookings = list(Booking.objects.filter(start_date__lte=target_date + timedelta(days=2), end_date__gte=target_date - timedelta(days=3)).select_related("group_profile"))
    needs, _ = ermittle_tages_bedarfe([target_date], bookings)
    assignments = list(DailyShiftAssignment.objects.filter(roster=roster, date=target_date))
    uncovered = compute_uncovered_for_day(needs.get(target_date.strftime("%Y-%m-%d"), {}), assignments)
    source_approved_free_wish = _is_approved_free_wish(source_emp.id, target_date, src_assignment.display_code)
    target_approved_free_wish = _is_approved_free_wish(target_emp.id, target_date, tgt_assignment.display_code)

    return JsonResponse({
        "ok": True,
        "date": target_date.isoformat(),
        "message": f"Dienst am {target_date.strftime('%d.%m.')} zwischen {source_emp.short_name} und {target_emp.short_name} getauscht.",
        "uncovered_str": ", ".join(uncovered),
        "prev_source_manual": prev_source_manual,
        "prev_target_manual": prev_target_manual,
        "source": {
            "employee_id": source_emp.id,
            "slot1": src_assignment.slot1,
            "slot2": src_assignment.slot2,
            "has_m": src_assignment.has_m,
            "display_code": src_assignment.display_code,
            "style_classes": get_shift_style(src_assignment.slot1, src_assignment.has_m, src_assignment.slot2, source_approved_free_wish),
            "is_approved_free_wish": source_approved_free_wish,
            "is_manually_edited": src_assignment.is_manually_edited,
        },
        "target": {
            "employee_id": target_emp.id,
            "slot1": tgt_assignment.slot1,
            "slot2": tgt_assignment.slot2,
            "has_m": tgt_assignment.has_m,
            "display_code": tgt_assignment.display_code,
            "style_classes": get_shift_style(tgt_assignment.slot1, tgt_assignment.has_m, tgt_assignment.slot2, target_approved_free_wish),
            "is_approved_free_wish": target_approved_free_wish,
            "is_manually_edited": tgt_assignment.is_manually_edited,
        },
    })
