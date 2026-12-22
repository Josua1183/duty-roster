import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.template.loader import render_to_string
from apps.common.htmx import add_toast_trigger, append_pending_absence_badges, drawer_redirect_response, is_drawer_request, is_htmx
from apps.common.context_processors import is_simple_mode_user
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .forms import AbsenceForm, EmployeeAbsenceForm, SickLeaveForm, WishBlockForm
from .models import AbsenceRequest, OpenShiftGap, ReplacementRequest, WishBlock, close_gap
from .services import close_absence_gaps, close_sick_leave_gaps, sync_absence_dates, sync_absence_to_roster, sync_manual_sick_leave
from apps.common.notifications import direct_assignment_candidates, notify_absence_decision, notify_replacement_request, notify_sick_leave_reported, replacement_candidates, project_candidates, uncovered_candidates
from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.bookings.models import Booking
from apps.common.services.solver_service import ermittle_tages_bedarfe
from apps.roster.services import compute_uncovered_for_day
from apps.users.models import EmployeeProfile

staff_required = user_passes_test(lambda user: user.is_authenticated and user.is_staff)


def _dates(absence):
    day = absence.start_date
    while day <= absence.end_date:
        yield day
        day += datetime.timedelta(days=1)


def register_sick_leave(absence):
    from datetime import timedelta
    from django.utils import timezone

    current = absence.start_date
    while current <= absence.end_date:
        roster = MonthlyRoster.objects.filter(year=current.year, month=current.month).first()
        if roster is not None:
            assignment = DailyShiftAssignment.objects.filter(roster=roster, employee=absence.employee, date=current).first()
            if assignment and (assignment.has_m or any(code not in ("F", "-", "U", "KR", "SC", "P") for code in (assignment.slot1, assignment.slot2))):
                OpenShiftGap.objects.get_or_create(
                    roster=roster, date=current, original_employee=absence.employee,
                    defaults={"missing_slot1": assignment.slot1, "missing_slot2": assignment.slot2, "missing_m": assignment.has_m},
                )
            if absence.absence_type == "KR":
                if assignment and assignment.slot1 != "KR":
                    sync_manual_sick_leave(roster, absence.employee, current, assignment)
                DailyShiftAssignment.objects.update_or_create(
                    roster=roster, employee=absence.employee, date=current,
                    defaults={"slot1": "KR", "slot2": "-", "has_m": False, "is_manually_edited": True},
                )
        current += timedelta(days=1)


def gap_context(request, gap):
    voluntary = replacement_candidates(gap)
    requested_employee_ids = set(gap.requests.values_list("employee_id", flat=True))
    return {
        "gap": gap,
        "internal_candidates": project_candidates(gap),
        "voluntary_candidates": voluntary,
        "direct_candidates": direct_assignment_candidates(gap, getattr(request.user, "profile", None)),
        "current_profile": getattr(request.user, "profile", None),
        "requested_employee_ids": requested_employee_ids,
        "has_unrequested_volunteers": any(employee.pk not in requested_employee_ids for employee in voluntary),
    }


@staff_required
@require_POST
def gap_dismiss(request, pk):
    gap = get_object_or_404(OpenShiftGap, pk=pk, status=OpenShiftGap.STATUS_OPEN)
    from django.utils import timezone

    gap.status = OpenShiftGap.STATUS_CLOSED
    gap.closed_at = timezone.now()
    gap.save(update_fields=["status", "closed_at"])
    gap.requests.filter(status=ReplacementRequest.STATUS_PENDING).update(status=ReplacementRequest.STATUS_EXPIRED, responded_at=timezone.now())
    message = "Anfrage abgebrochen." if gap.source_type == "UNCOVERED" else "Die Lücke wurde geschlossen."
    if is_htmx(request):
        response = HttpResponse("")
        scope = request.POST.get("scope")
        if scope == "roster":
            has_remaining_gaps = OpenShiftGap.objects.filter(
                roster=gap.roster, source_type="UNCOVERED", status=OpenShiftGap.STATUS_OPEN,
            ).exists()
        elif scope == "dashboard":
            has_remaining_gaps = OpenShiftGap.objects.filter(
                source_type="UNCOVERED", status=OpenShiftGap.STATUS_OPEN, date__gte=timezone.localdate(),
            ).exists()
        else:
            has_remaining_gaps = True
        if scope and not has_remaining_gaps:
            response.write('<section id="open-uncovered-gaps" hx-swap-oob="delete"></section>')
        return add_toast_trigger(response, message)
    messages.success(request, message)
    return redirect(_safe_next_url(request, "home"))


@staff_required
@require_GET
def gap_candidates(request, pk):
    gap = get_object_or_404(OpenShiftGap, pk=pk, status=OpenShiftGap.STATUS_OPEN)
    return render(request, "absences/_gap_candidates.html", gap_context(request, gap))


@staff_required
@require_POST
def gap_assign_internal(request, pk, employee_pk):
    gap = get_object_or_404(OpenShiftGap, pk=pk, status=OpenShiftGap.STATUS_OPEN)
    employee = get_object_or_404(EmployeeProfile, pk=employee_pk)
    if employee not in project_candidates(gap):
        message, level = "Diese Person erfüllt die geprüften Voraussetzungen nicht.", "error"
    else:
        assignment = DailyShiftAssignment.objects.get(roster=gap.roster, employee=employee, date=gap.date)
        old_slot1, old_slot2 = assignment.slot1, assignment.slot2
        with transaction.atomic():
            if not close_gap(gap, employee):
                message, level = "Die Lücke wurde bereits vergeben.", "info"
            else:
                DailyShiftAssignment.objects.filter(pk=assignment.pk).update(
                    slot1=gap.missing_slot1 if gap.missing_slot1 not in ("", "-", "F") else old_slot1,
                    slot2=gap.missing_slot2 if gap.missing_slot2 not in ("", "-", "F") else old_slot2,
                    has_m=gap.missing_m or assignment.has_m, is_manually_edited=True,
                )
                message, level = f"{employee.short_name} übernimmt die Lücke am {gap.date:%d.%m.}.", "success"
    if is_htmx(request):
        return add_toast_trigger(HttpResponse(""), message, level=level)
    getattr(messages, level)(request, message)
    return redirect("home")

@staff_required
@require_POST
def gap_assign_direct(request, pk, employee_pk):
    gap = get_object_or_404(OpenShiftGap, pk=pk, status=OpenShiftGap.STATUS_OPEN)
    employee = get_object_or_404(EmployeeProfile, pk=employee_pk)
    candidates = direct_assignment_candidates(gap, getattr(request.user, "profile", None))
    if employee not in candidates:
        message, level = "Diese Person ist für die direkte Übernahme nicht verfügbar oder hat nicht alle benötigten Fähigkeiten.", "error"
    elif not close_gap(gap, employee):
        message, level = "Die Lücke wurde bereits vergeben.", "info"
    else:
        message, level = f"{employee.short_name} übernimmt die Lücke am {gap.date:%d.%m.} direkt.", "success"
    if is_htmx(request):
        return add_toast_trigger(HttpResponse(""), message, level=level)
    getattr(messages, level)(request, message)
    return redirect("home")


@staff_required
def uncovered_request_create(request, year, month):
    from datetime import date

    roster = get_object_or_404(MonthlyRoster, year=year, month=month)
    if request.method == "GET":
        code = request.GET.get("code", "").upper()
        raw_day = request.GET.get("date", "")
        try:
            day = date.fromisoformat(raw_day)
        except ValueError:
            return HttpResponse(status=400)
        if day.year != year or day.month != month or code not in {"K", "S", "FD", "KL", "H", "HL", "HR"}:
            return HttpResponse(status=400)
        return render(request, "absences/_uncovered_request_modal.html", {"year": year, "month": month, "day": day, "code": code, "candidates": uncovered_candidates(roster, day, code)})
    try:
        day = date.fromisoformat(request.POST.get("date", ""))
    except ValueError:
        return HttpResponse(status=400)
    if day.year != year or day.month != month:
        return HttpResponse(status=400)
    code = request.POST.get("code", "").upper()
    if code not in {"K", "S", "FD", "KL", "H", "HL", "HR"}:
        return HttpResponse(status=400)
    assignment_rows = list(DailyShiftAssignment.objects.filter(roster=roster, date=day))
    bookings = list(Booking.objects.filter(start_date__lte=day + datetime.timedelta(days=2), end_date__gte=day - datetime.timedelta(days=3)).select_related("group_profile"))
    demands, _ = ermittle_tages_bedarfe([day], bookings)
    uncovered = compute_uncovered_for_day(demands.get(day.isoformat(), {}), assignment_rows)
    if not any(item == code or item.endswith("x" + code) for item in uncovered):
        messages.error(request, "Dieser Dienst ist laut aktuellem Bedarf nicht offen.")
        return redirect("monatsplan_ansicht", year=year, month=month)
    slot1, slot2 = ("-", code) if code == "FD" and "FD_anreise" in demands.get(day.isoformat(), {}) else (code, code if code in {"KL", "S", "HL"} else "-")
    existing_gaps = OpenShiftGap.objects.filter(roster=roster, date=day, original_employee=None, source_type="UNCOVERED", missing_slot1=slot1, missing_slot2=slot2, status=OpenShiftGap.STATUS_OPEN)
    gap = existing_gaps.first()
    if gap is None:
        gap = OpenShiftGap.objects.create(roster=roster, date=day, original_employee=None, source_type="UNCOVERED", missing_slot1=slot1, missing_slot2=slot2)
    candidates = uncovered_candidates(roster, day, code)
    selected = {str(item) for item in request.POST.getlist("employees")}
    created = 0
    for employee in candidates:
        if str(employee.pk) in selected:
            item, was_created = ReplacementRequest.objects.get_or_create(gap=gap, employee=employee)
            if was_created:
                notify_replacement_request(item)
                created += 1
    messages.success(request, f"{created} Ersatzanfrage(n) versendet.")
    return redirect("monatsplan_ansicht", year=year, month=month)


@staff_required
@require_POST
def gap_request_volunteers(request, pk):
    gap = get_object_or_404(OpenShiftGap, pk=pk, status=OpenShiftGap.STATUS_OPEN)
    ids = request.POST.getlist("employees")
    candidates = {str(employee.pk): employee for employee in replacement_candidates(gap)}
    created = 0
    for employee_id in ids:
        employee = candidates.get(employee_id)
        if employee:
            item, was_created = ReplacementRequest.objects.get_or_create(gap=gap, employee=employee)
            if was_created:
                notify_replacement_request(item)
                created += 1
    message = f"{created} Ersatzanfrage(n) versendet."
    messages.success(request, message)
    if is_htmx(request):
        return _htmx_response(request, "absences/_gap_candidates.html", gap_context(request, gap), message)
    return redirect("home")


@login_required
@require_POST
def replacement_respond(request, pk):
    profile = getattr(request.user, "profile", None)
    replacement = get_object_or_404(ReplacementRequest.objects.select_related("gap", "employee"), pk=pk, employee=profile)
    if replacement.employee_id != getattr(profile, "pk", None):
        return redirect("login")
    if replacement.status != ReplacementRequest.STATUS_PENDING or replacement.gap.status != OpenShiftGap.STATUS_OPEN:
        message = "Diese Ersatzanfrage ist nicht mehr offen."
        if is_htmx(request):
            return add_toast_trigger(HttpResponse(""), message, level="info")
        messages.info(request, message)
        return redirect("home")
    from django.utils import timezone
    if request.POST.get("action") == "accept":
        if not close_gap(replacement.gap, profile):
            replacement.refresh_from_db()
            message, level = "Die Lücke wurde bereits vergeben.", "info"
        else:
            replacement.refresh_from_db()
            message, level = "Danke, du übernimmst die Schicht.", "success"
    else:
        replacement.status = ReplacementRequest.STATUS_DECLINED
        replacement.responded_at = timezone.now()
        replacement.save(update_fields=["status", "responded_at"])
        message, level = "Du hast die Anfrage abgelehnt.", "info"
    if is_htmx(request):
        return add_toast_trigger(HttpResponse(""), message, level=level)
    getattr(messages, level)(request, message)
    return redirect("home")


@require_http_methods(["GET", "POST"])
def replacement_magic(request, token):
    replacement = get_object_or_404(ReplacementRequest.objects.select_related("gap", "gap__roster", "employee"), token=token)
    is_open = replacement.status == ReplacementRequest.STATUS_PENDING and replacement.gap.status == OpenShiftGap.STATUS_OPEN
    if request.method == "GET":
        return render(request, "absences/replacement_magic.html", {"replacement": replacement, "is_open": is_open})
    if not is_open:
        return render(request, "absences/replacement_magic.html", {"replacement": replacement, "is_open": False})
    if request.POST.get("action") == "accept":
        if close_gap(replacement.gap, replacement.employee):
            replacement.refresh_from_db()
        return render(request, "absences/replacement_magic.html", {"replacement": replacement, "is_open": False, "accepted": replacement.status == ReplacementRequest.STATUS_ACCEPTED})
    if request.POST.get("action") != "decline":
        return HttpResponse(status=400)
    from django.utils import timezone
    replacement.status = ReplacementRequest.STATUS_DECLINED
    replacement.responded_at = timezone.now()
    replacement.save(update_fields=["status", "responded_at"])
    return render(request, "absences/replacement_magic.html", {"replacement": replacement, "is_open": False, "declined": True})


def _htmx_response(request, template_name, context, message, *, badges=False):
    response = HttpResponse(render_to_string(template_name, context, request=request))
    if badges:
        append_pending_absence_badges(request, response)
    return add_toast_trigger(response, message)


def _safe_next_url(request, fallback="absence_board"):
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return next_url
    return fallback


@login_required
def absence_board(request):
    """Zentrale Tabelle für Wünsche, Urlaub & Schule (für alle Mitarbeitenden & die Leitung)."""
    from django.utils import timezone

    profile = getattr(request.user, "profile", None)
    status_filter = request.GET.get("status", "")
    type_filter = request.GET.get("type", "")
    person_filter = request.GET.get("person", "") if request.user.is_staff else ""
    current_period = request.GET.getlist("current", ["1"])[-1]
    if current_period not in {"0", "1", "2"}:
        current_period = "1"
    only_current = current_period == "1"
    today = timezone.localdate()

    sort_map = {"employee": "employee", "type": "type", "period": "period", "status": "status"}
    sort_key = request.GET.get("sort", "period")
    if sort_key not in sort_map:
        sort_key = "period"
    sort_dir = request.GET.get("dir", "asc")
    if sort_dir not in {"asc", "desc"}:
        sort_dir = "asc"
    if request.user.is_staff:
        quick_form = AbsenceForm(request.POST or None, direct_approved=True)
        if request.method == "POST":
            if quick_form.is_valid():
                absence = quick_form.save(commit=False)
                absence.status = "APPROVED"
                absence.save()
                sync_absence_to_roster(absence)
                messages.success(
                    request,
                    f"{absence.get_absence_type_display()} für {absence.employee.short_name} eingetragen & genehmigt.",
                )
                message = f"{absence.get_absence_type_display()} für {absence.employee.short_name} eingetragen & genehmigt."
                if is_htmx(request):
                    return _htmx_response(request, "absences/_absence_row.html", {"absence": absence, "next_url": _safe_next_url(request)}, message, badges=True)
                return redirect(_safe_next_url(request))
            messages.error(request, "Bitte prüfe die Eingaben im Formular.")

        base_qs = AbsenceRequest.objects.exclude(absence_type="KR").select_related("employee", "employee__user")
        absences = base_qs.annotate(
            status_order=Case(
                When(status="PENDING", then=Value(0)),
                When(status="APPROVED", then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            )
        )
        absence_sort_fields = {"employee": "employee__short_name", "type": "absence_type", "period": "start_date", "status": "status"}
        absences = absences.order_by("status_order", ("-" if sort_dir == "desc" else "") + absence_sort_fields[sort_key], "-id")
    else:
        quick_form = EmployeeAbsenceForm(request.POST or None, user=request.user)
        if request.method == "POST":
            if profile is None:
                messages.error(request, "Für deinen Benutzer existiert noch kein Mitarbeiterprofil.")
                return redirect("absence_board")
            if quick_form.is_valid():
                absence = quick_form.save(commit=False)
                absence.employee = profile
                absence.status = "APPROVED" if absence.absence_type == "KR" else "PENDING"
                if absence.absence_type == "KR":
                    absence.reason = absence.reason or "Krankmeldung"
                    absence.save()
                    register_sick_leave(absence)
                    messages.success(request, "Deine Krankmeldung ist sofort wirksam. Die Leitung wurde informiert.")
                else:
                    absence.save()
                    messages.success(request, f"Dein {absence.get_absence_type_display()} wurde eingetragen und wartet auf die Freigabe durch die Leitung.")
                message = f"Dein {absence.get_absence_type_display()} wurde eingetragen und wartet auf die Freigabe durch die Leitung."
                if is_htmx(request):
                    return _htmx_response(request, "absences/_absence_row.html", {"absence": absence, "next_url": _safe_next_url(request)}, message, badges=True)
                return redirect(_safe_next_url(request))
            if is_htmx(request):
                error = next(iter(quick_form.errors.values()), ["Bitte prüfe das Datum und deine Angaben."])[0]
                return add_toast_trigger(HttpResponse("", status=422), error, level="error")
            messages.error(request, "Bitte prüfe das Datum und deine Angaben.")

        base_qs = (
            AbsenceRequest.objects.filter(employee=profile).exclude(absence_type="KR").select_related("employee")
            if profile is not None
            else AbsenceRequest.objects.none()
        )
        absences = base_qs.order_by("-start_date", "-id")

    pending_count = base_qs.filter(status="PENDING").count()
    approved_count = base_qs.filter(status="APPROVED").count()
    rejected_count = base_qs.filter(status="REJECTED").count()

    if current_period == "1":
        absences = absences.filter(end_date__gte=today)
    elif current_period == "2":
        absences = absences.filter(end_date__gte=today.replace(day=1))
    if status_filter in {choice[0] for choice in AbsenceRequest.STATUS_CHOICES}:
        absences = absences.filter(status=status_filter)
    if type_filter in {"F", "U", "SC"}:
        absences = absences.filter(absence_type=type_filter)
    if person_filter.isdigit() and request.user.is_staff:
        absences = absences.filter(employee_id=person_filter)

    template = "absences/simple_absence_list.html" if is_simple_mode_user(request.user) else "absences/absence_list.html"
    return render(
        request,
        template,
        {
            "absences": absences,
            "quick_form": quick_form,
            "profile": profile,
            "selected_status": status_filter,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "selected_type": type_filter,
            "selected_person": person_filter,
            "only_current": only_current,
            "current_period": current_period,
            "has_active_filters": bool(status_filter or type_filter or person_filter or not only_current),
            "employees": EmployeeProfile.objects.select_related("user").filter(user__is_active=True).order_by("short_name") if request.user.is_staff else [],
            "status_choices": AbsenceRequest.STATUS_CHOICES,
            "type_choices": [choice for choice in AbsenceRequest.TYPE_CHOICES if choice[0] != "KR"],
            "pending_count": pending_count,
            "approved_count": approved_count,
            "rejected_count": rejected_count,
            "wish_blocks": WishBlock.objects.filter(end_date__gte=today),
            "wish_block_form": WishBlockForm() if request.user.is_staff else None,
            "wish_block_count": WishBlock.objects.filter(end_date__gte=today).count() if request.user.is_staff else 0,
        },
    )


@login_required
def sick_leave(request):
    """Notfallformular für sofort wirksame Krankmeldungen und Staff-Übersicht."""
    from django.utils import timezone
    profile = getattr(request.user, "profile", None)
    simple_mode = is_simple_mode_user(request.user)
    can_manage = not simple_mode and (request.user.is_staff or (profile is not None and profile.role_type == "LEITUNG"))
    form = SickLeaveForm(request.POST or None, manager=can_manage)
    if request.method == "POST":
        if profile is None:
            messages.error(request, "Für deinen Benutzer existiert noch kein Mitarbeiterprofil.")
        elif form.is_valid():
            absence = form.save(commit=False)
            absence.employee = form.cleaned_data.get("employee") or profile
            absence.absence_type = "KR"
            absence.status = "APPROVED"
            absence.acknowledged_by_staff = request.user.is_staff
            absence.save()
            register_sick_leave(absence)
            notify_sick_leave_reported(absence)
            messages.success(request, f"Krankmeldung für {absence.employee.short_name} wurde erstellt.")
            return redirect("sick_leave")
        else:
            messages.error(request, "Bitte prüfe das Datum und deine Angaben.")

    current_period = request.GET.getlist("current", ["1"])[-1]
    if current_period not in {"0", "1", "2"}:
        current_period = "1"
    only_current = current_period == "1"
    person_filter = request.GET.get("person", "") if can_manage else ""
    acknowledged_filter = request.GET.get("acknowledged", "") if can_manage else ""
    sick_leaves = []
    my_sick_leaves = AbsenceRequest.objects.filter(employee=profile, absence_type="KR", status="APPROVED", end_date__gte=timezone.localdate()).order_by("start_date") if profile else []
    if can_manage:
        sick_leaves = AbsenceRequest.objects.filter(absence_type="KR", status="APPROVED").select_related("employee")
        if current_period == "1":
            sick_leaves = sick_leaves.filter(end_date__gte=timezone.localdate())
        elif current_period == "2":
            sick_leaves = sick_leaves.filter(end_date__gte=timezone.localdate().replace(day=1))
        if person_filter.isdigit():
            sick_leaves = sick_leaves.filter(employee_id=person_filter)
        if acknowledged_filter == "no":
            sick_leaves = sick_leaves.filter(acknowledged_by_staff=False)
        elif acknowledged_filter == "yes":
            sick_leaves = sick_leaves.filter(acknowledged_by_staff=True)
        sick_sort_map = {"employee": "employee", "period": "period", "status": "status"}
        sick_sort = request.GET.get("sort", "period")
        if sick_sort not in sick_sort_map:
            sick_sort = "period"
        sick_dir = request.GET.get("dir", "asc")
        if sick_dir not in {"asc", "desc"}:
            sick_dir = "asc"
        sick_fields = {"employee": "employee__short_name", "period": "start_date", "status": "acknowledged_by_staff"}
        sick_leaves = sick_leaves.order_by("acknowledged_by_staff", ("-" if sick_dir == "desc" else "") + sick_fields[sick_sort], "id")
    else:
        sick_sort, sick_dir = "period", "asc"
    return render(request, "absences/sick_leave_form.html", {
        "form": form,
        "sick_leaves": sick_leaves,
        "my_sick_leaves": my_sick_leaves,
        "only_current": only_current,
        "current_period": current_period,
        "selected_person": person_filter,
        "selected_acknowledged": acknowledged_filter,
        "sort_key": sick_sort,
        "sort_dir": sick_dir,
        "has_active_filters": bool(person_filter or acknowledged_filter or not only_current),
        "employees": EmployeeProfile.objects.select_related("user").filter(user__is_active=True).order_by("short_name") if can_manage else [],
        "is_manager": can_manage,
    })


@staff_required
@require_POST
def sick_leave_acknowledge(request, pk):
    absence = get_object_or_404(AbsenceRequest, pk=pk, absence_type="KR", status="APPROVED")
    absence.acknowledged_by_staff = True
    absence.save(update_fields=["acknowledged_by_staff"])
    message = f"Krankmeldung von {absence.employee.short_name} wurde zur Kenntnis genommen."
    messages.success(request, message)
    if is_htmx(request):
        return _htmx_response(request, "absences/_sick_leave_card.html", {"absence": absence, "next_url": _safe_next_url(request, "sick_leave")}, message)
    return redirect(_safe_next_url(request, "sick_leave"))


@staff_required
@require_POST
def sick_leave_cancel(request, pk):
    absence = get_object_or_404(AbsenceRequest, pk=pk, absence_type="KR", status="APPROVED")
    with transaction.atomic():
        closed_gap_ids = list(OpenShiftGap.objects.filter(
            original_employee=absence.employee, date__range=(absence.start_date, absence.end_date), status=OpenShiftGap.STATUS_OPEN,
        ).values_list("pk", flat=True))
        close_absence_gaps(absence)
        sync_absence_to_roster(absence, force_remove=True)
        absence.delete()
    message = "Krankmeldung wurde storniert."
    messages.success(request, message)
    if is_htmx(request):
        response = HttpResponse("".join(f'<article id="gap-card-{gap_id}" hx-swap-oob="delete"></article>' for gap_id in closed_gap_ids))
        return add_toast_trigger(response, message)
    return redirect(_safe_next_url(request, "sick_leave"))


@staff_member_required
def absence_list(request):
    return absence_board(request)


@staff_member_required
@require_GET
def wish_block_manage(request):
    from django.utils import timezone

    if not is_drawer_request(request):
        return redirect("absence_board")
    wish_blocks = WishBlock.objects.filter(end_date__gte=timezone.localdate())
    return render(request, "absences/_wish_block_drawer.html", {
        "wish_blocks": wish_blocks,
        "wish_block_form": WishBlockForm(),
    })


@staff_member_required
@require_POST
def wish_block_create(request):
    drawer_mode = is_drawer_request(request)
    form = WishBlockForm(request.POST)
    if form.is_valid():
        wish_block = form.save(commit=False)
        wish_block.created_by = request.user
        wish_block.save()
        messages.success(request, "Freiwunschsperre wurde angelegt.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("absence_list"))
    else:
        if drawer_mode:
            from django.utils import timezone

            return render(request, "absences/_wish_block_drawer.html", {
                "wish_blocks": WishBlock.objects.filter(end_date__gte=timezone.localdate()),
                "wish_block_form": form,
            })
        messages.error(request, "Freiwunschsperre konnte nicht angelegt werden. Bitte prüfe Zeitraum und Angaben.")
    return redirect("absence_board")


@staff_member_required
@require_POST
def wish_block_delete(request, pk):
    drawer_mode = is_drawer_request(request)
    wish_block = get_object_or_404(WishBlock, pk=pk)
    wish_block.delete()
    messages.success(request, "Freiwunschsperre wurde gelöscht.")
    if drawer_mode:
        return drawer_redirect_response(request, reverse("absence_list"))
    return redirect("absence_board")


@staff_required
def absence_create(request):
    drawer_mode = is_drawer_request(request)
    form = AbsenceForm(request.POST or None, direct_approved=True)
    if request.method == "POST" and form.is_valid():
        absence = form.save(commit=False)
        absence.status = "APPROVED"
        absence.save()
        sync_absence_to_roster(absence)
        messages.success(request, "Abwesenheit wurde direkt genehmigt angelegt.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("absence_list"))
        return redirect("absence_list")
    template = "absences/_absence_form_drawer.html" if drawer_mode else "absences/absence_form.html"
    return render(request, template, {"form": form, "is_create": True, "drawer_mode": drawer_mode})


@staff_required
def absence_edit(request, pk):
    drawer_mode = is_drawer_request(request)
    absence = get_object_or_404(AbsenceRequest, pk=pk)
    old_absence = AbsenceRequest.objects.get(pk=pk)
    form = AbsenceForm(request.POST or None, instance=absence)
    if request.method == "POST" and form.is_valid():
        saved_absence = form.save(commit=False)
        if old_absence.status == "APPROVED":
            saved_absence.pk = old_absence.pk
            removed_dates = []
            if old_absence.absence_type == "KR":
                day = old_absence.start_date
                while day <= old_absence.end_date:
                    if not (saved_absence.absence_type == "KR" and saved_absence.status == "APPROVED"
                            and saved_absence.start_date <= day <= saved_absence.end_date):
                        removed_dates.append(day)
                    day += datetime.timedelta(days=1)
            close_sick_leave_gaps(old_absence.employee, removed_dates)
            if old_absence.absence_type == "KR":
                sync_absence_dates(old_absence, removed_dates, force_remove=True)
            else:
                sync_absence_to_roster(old_absence, force_remove=True)
        saved_absence.save()
        if old_absence.absence_type == "KR" and saved_absence.absence_type == "KR" and saved_absence.status == "APPROVED":
            sync_absence_dates(saved_absence, _dates(saved_absence))
        else:
            sync_absence_to_roster(saved_absence)
        messages.success(request, "Abwesenheit wurde gespeichert.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("absence_list"))
        return redirect("absence_list")
    template = "absences/_absence_form_drawer.html" if drawer_mode else "absences/absence_form.html"
    return render(request, template, {"form": form, "absence": absence, "is_create": False, "drawer_mode": drawer_mode})


@staff_required
@require_POST
def absence_approve(request, pk):
    absence = get_object_or_404(AbsenceRequest.objects.select_related("employee"), pk=pk)
    absence.status = "APPROVED"
    absence.save(update_fields=["status"])
    sync_absence_to_roster(absence)
    notify_absence_decision(absence)
    message = f"{absence.get_absence_type_display()} von {absence.employee.short_name} genehmigt."
    if is_htmx(request):
        return _htmx_response(request, "absences/_absence_row.html", {"absence": absence, "next_url": _safe_next_url(request)}, message, badges=True)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "id": absence.id, "status": absence.status, "status_display": absence.get_status_display()})
    messages.success(request, message)
    return redirect(_safe_next_url(request))


@staff_required
@require_POST
def absence_reject(request, pk):
    absence = get_object_or_404(AbsenceRequest.objects.select_related("employee"), pk=pk)
    if absence.absence_type == "KR":
        close_absence_gaps(absence)
        sync_absence_to_roster(absence, force_remove=True)
    absence.status = "REJECTED"
    absence.save(update_fields=["status"])
    sync_absence_to_roster(absence)
    notify_absence_decision(absence)
    message = f"{absence.get_absence_type_display()} von {absence.employee.short_name} abgelehnt."
    if is_htmx(request):
        return _htmx_response(request, "absences/_absence_row.html", {"absence": absence, "next_url": _safe_next_url(request)}, message, badges=True)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "id": absence.id, "status": absence.status, "status_display": absence.get_status_display()})
    messages.info(request, message)
    return redirect(_safe_next_url(request))


@staff_required
@require_POST
def absence_delete(request, pk):
    absence = get_object_or_404(AbsenceRequest, pk=pk)
    close_absence_gaps(absence)
    sync_absence_to_roster(absence, force_remove=True)
    absence.delete()
    messages.success(request, "Eintrag wurde gelöscht.")
    return redirect(_safe_next_url(request))


@login_required
@require_POST
def absence_withdraw(request, pk):
    profile = getattr(request.user, "profile", None)
    absence = get_object_or_404(AbsenceRequest, pk=pk)
    if not request.user.is_staff:
        if profile is None or absence.employee_id != profile.id or absence.status != "PENDING":
            messages.error(request, "Du kannst nur eigene noch offene Wünsche zurückziehen.")
            return redirect(_safe_next_url(request))
    else:
        close_absence_gaps(absence)
        sync_absence_to_roster(absence, force_remove=True)
    absence.delete()
    message = "Wunsch wurde zurückgezogen."
    messages.success(request, message)
    if is_htmx(request):
        response = HttpResponse("")
        append_pending_absence_badges(request, response)
        return add_toast_trigger(response, message)
    return redirect(_safe_next_url(request))
