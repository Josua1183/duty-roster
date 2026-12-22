from collections import defaultdict
from calendar import monthrange
from datetime import date, datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.common.htmx import add_toast_trigger, drawer_redirect_response, is_drawer_request, is_htmx
from apps.common.context_processors import is_simple_mode_user

from .forms import ClockOutForm, SimpleTimeEntryForm, TimeEntryForm
from .models import TimeBreak, TimeEntry
from .services import month_summary, year_summary, year_to_date_balance


staff_required = user_passes_test(lambda user: user.is_authenticated and user.is_staff)


def open_entry_for(profile):
    return TimeEntry.objects.filter(employee=profile, clock_out__isnull=True).order_by("-clock_in").first()


def _daily_summary(profile, entries, year, month):
    from apps.absences.models import AbsenceRequest
    from apps.common.models import GlobalSettings

    daily = defaultdict(lambda: {"hours": 0.0, "pause_seconds": 0, "is_open": False, "credits": set()})
    for entry in entries:
        day = timezone.localdate(entry.clock_in)
        daily[day]["hours"] += entry.hours_worked
        daily[day]["pause_seconds"] += entry.break_seconds
        daily[day]["is_open"] = daily[day]["is_open"] or entry.clock_out is None

    month_start = date(year, month, 1)
    month_end = date(year, month, monthrange(year, month)[1])
    effective_start = profile.employment_start_date or GlobalSettings.load().timekeeping_start_date
    absences = AbsenceRequest.objects.filter(
        employee=profile,
        status="APPROVED",
        absence_type__in=("U", "KR", "SC"),
        start_date__lte=month_end,
        end_date__gte=month_start,
    )
    for absence in absences:
        day = max(month_start, absence.start_date)
        last_day = min(month_end, absence.end_date)
        while day <= last_day:
            if (
                day.weekday() < 5
                and (effective_start is None or day >= effective_start)
                and (profile.employment_end_date is None or day <= profile.employment_end_date)
            ):
                daily[day]["credits"].add(absence.get_absence_type_display())
            day = date.fromordinal(day.toordinal() + 1)

    daily_totals = []
    for day, values in sorted(daily.items()):
        pause_minutes = round(values["pause_seconds"] / 60)
        daily_totals.append({
            "date": day,
            "hours": round(values["hours"], 2),
            "pause_display": f"{pause_minutes} min" if pause_minutes < 60 else f"{pause_minutes // 60} h {pause_minutes % 60:02d} min",
            "is_open": values["is_open"],
            "credits": sorted(values["credits"]),
        })
    return daily_totals


def _summary_metrics(profile, year, month):
    month_data = month_summary(profile, year, month)
    year_months, year_totals = year_summary(profile, year)
    today = timezone.localdate()
    through_month = min(month, today.month) if year == today.year else 12
    ytd_months = year_months[:through_month]
    ytd_balance = (
        sum((row["balance"] or 0 for row in ytd_months), 0)
        if any(row["target"] is not None for row in ytd_months) else None
    )
    return {
        "month_summary_data": month_data,
        "ytd_balance": ytd_balance,
        "vacation_remaining": year_totals["remaining_vacation"],
    }


def _clock_context(profile, year, month, *, include_summary=True):
    entries = list(month_entries(profile, year, month))
    if include_summary:
        daily_totals = _daily_summary(profile, entries, year, month)
    else:
        daily = defaultdict(float)
        for entry in entries:
            daily[timezone.localdate(entry.clock_in)] += entry.hours_worked
        daily_totals = [{"date": day, "hours": round(hours, 2)} for day, hours in sorted(daily.items())]
    context = {
        "profile": profile,
        "open_time_entry": open_entry_for(profile),
        "today": timezone.localdate(),
        "year": year,
        "month": month,
        "show_summary": True,
        "entries": entries,
        "daily_totals": daily_totals,
        "month_total": round(sum(entry.hours_worked for entry in entries), 2),
    }
    if include_summary:
        context.update(_summary_metrics(profile, year, month))
    return context


def _clock_card_partial(request, profile, form=None, error=None):
    context = _clock_context(profile, *selected_month(request), include_summary=False)
    context.update({"clock_out_form": form, "clock_out_error": error})
    return render(request, "timekeeping/clock_card.html", context)


def _htmx_clock_response(request, profile, message, *, level="success", status=200):
    year, month = selected_month(request)
    include_summary = request.POST.get("show_summary") == "1" and not is_simple_mode_user(request.user)
    context = _clock_context(profile, year, month, include_summary=include_summary)
    response = render(request, "timekeeping/clock_card.html", context, status=status)
    if include_summary:
        summary = render(request, "timekeeping/_summary.html", {**context, "oob": True})
        response.write(summary.content.decode())
    return add_toast_trigger(response, message, level=level)


def _clock_action_response(request, profile, message, *, level="success", status=200):
    if is_htmx(request):
        return _htmx_clock_response(request, profile, message, level=level, status=status)
    if level == "error":
        messages.error(request, message)
    else:
        messages.success(request, message)
    return redirect(request.POST.get("next") or "timekeeping_overview")


def selected_month(request):
    today = timezone.localdate()
    try:
        year = int(request.POST.get("year", request.GET.get("year", today.year)))
        month = int(request.POST.get("month", request.GET.get("month", today.month)))
        datetime(year, month, 1)
    except (TypeError, ValueError):
        year, month = today.year, today.month
    return year, month


def month_entries(profile, year, month):
    return TimeEntry.objects.filter(employee=profile, clock_in__year=year, clock_in__month=month).order_by("clock_in")


def _lock_profile(profile):
    from apps.users.models import EmployeeProfile
    return EmployeeProfile.objects.select_for_update().get(pk=profile.pk)


def _locked_open_entry(profile):
    return TimeEntry.objects.select_for_update().filter(
        employee=profile, clock_out__isnull=True,
    ).order_by("-clock_in").first()


def _clock_in_locked(profile):
    with transaction.atomic():
        _lock_profile(profile)
        if _locked_open_entry(profile):
            return False
        TimeEntry.objects.create(employee=profile, clock_in=timezone.now())
        return True


def _clock_out_locked(profile, entry_id, form_data):
    with transaction.atomic():
        _lock_profile(profile)
        entry = TimeEntry.objects.select_for_update().filter(
            pk=entry_id, employee=profile, clock_out__isnull=True,
        ).first()
        if entry is None:
            return None, None, False
        form = ClockOutForm(form_data, instance=entry)
        if not form.is_valid():
            return entry, form, False
        entry = form.save(commit=False)
        if not entry.clock_out:
            entry.clock_out = timezone.now()
        pause = entry.active_break
        if pause:
            pause.ended_at = entry.clock_out
            pause.save(update_fields=("ended_at",))
        if (entry.clock_out - entry.clock_in).total_seconds() - entry.break_seconds < 60:
            entry.delete()
            return entry, form, "discarded"
        entry.save()
        return entry, form, "saved"


def _mutate_break(profile, entry_id, *, start):
    with transaction.atomic():
        _lock_profile(profile)
        entry = get_object_or_404(TimeEntry.objects.select_for_update(), pk=entry_id, employee=profile, clock_out__isnull=True)
        pause = entry.active_break
        if start and pause or not start and not pause:
            return False
        if start:
            TimeBreak.objects.create(time_entry=entry, started_at=timezone.now())
        else:
            pause.ended_at = timezone.now()
            pause.save(update_fields=("ended_at",))
        return True


@login_required
def timekeeping_overview(request):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    year, month = selected_month(request)
    entries = list(month_entries(profile, year, month))
    daily = defaultdict(float)
    for entry in entries:
        daily[timezone.localdate(entry.clock_in)] += entry.hours_worked
    simple_mode = is_simple_mode_user(request.user)
    daily_totals = (
        [{"date": day, "hours": round(hours, 2)} for day, hours in sorted(daily.items())]
        if simple_mode else _daily_summary(profile, entries, year, month)
    )
    summary_metrics = {} if simple_mode else _summary_metrics(profile, year, month)
    staff_totals = []
    staff_entries = []
    staff_sort, staff_dir = "employee", "asc"
    selected_employee_id = request.GET.get("employee")
    selected_employee = None
    if request.user.is_staff:
        from apps.users.models import EmployeeProfile
        staff_employees = EmployeeProfile.objects.select_related("user").filter(user__is_active=True).order_by("short_name")
        if selected_employee_id:
            selected_employee = (
                staff_employees.filter(pk=selected_employee_id).first()
                or EmployeeProfile.objects.select_related("user").filter(pk=selected_employee_id).first()
            )
        staff_employee_rows = []
        for employee in staff_employees:
            employee_entries = list(month_entries(employee, year, month))
            total = sum(entry.hours_worked for entry in employee_entries)
            summary = month_summary(employee, year, month)
            open_entry = open_entry_for(employee)
            staff_totals.append({
                "employee": employee,
                "hours": round(total, 2),
                "target": summary["target"],
                "balance": summary["balance"],
                "warning": open_entry is not None,
                "status": "Pause" if open_entry and open_entry.active_break else "Eingestempelt" if open_entry else "Bereit",
            })
            staff_employee_rows.append({"employee": employee, "hours": round(total, 2), "entries": employee_entries})
        if selected_employee is None and selected_employee_id:
            selected_employee_id = None
        if selected_employee:
            staff_entries = list(month_entries(selected_employee, year, month))
        staff_sort_map = {"employee": "employee", "hours": "hours"}
        staff_sort = request.GET.get("sort", "employee")
        if staff_sort not in staff_sort_map:
            staff_sort = "employee"
        staff_dir = request.GET.get("dir", "asc")
        if staff_dir not in {"asc", "desc"}:
            staff_dir = "asc"
        if staff_sort == "hours":
            staff_totals.sort(key=lambda item: item["hours"], reverse=(staff_dir == "desc"))
        else:
            staff_totals.sort(key=lambda item: item["employee"].short_name.lower(), reverse=(staff_dir == "desc"))
    month_name = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")[month - 1]
    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    month_names = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
    template = "timekeeping/simple_overview.html" if simple_mode else "timekeeping/overview.html"
    return render(request, template, {
        "profile": profile,
        "open_entry": open_entry_for(profile),
        "today": timezone.localdate(),
        "year": year,
        "month": month,
        "entries": entries,
        "daily_totals": daily_totals,
        "month_total": round(sum(entry.hours_worked for entry in entries), 2),
        "staff_totals": staff_totals,
        "sort_key": staff_sort,
        "sort_dir": staff_dir,
        "staff_entries": staff_entries,
        "selected_employee": selected_employee,
        "month_name": month_name,
        "prev_year": prev_year,
        "prev_month": prev_month,
        "next_year": next_year,
        "next_month": next_month,
        "prev_month_name": month_names[prev_month - 1],
        "next_month_name": month_names[next_month - 1],
        **summary_metrics,
    })


@login_required
@require_POST
def clock_in(request):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    started = _clock_in_locked(profile)
    message = "Arbeitszeit gestartet." if started else "Du bist bereits eingestempelt. Bitte beende zuerst den offenen Eintrag."
    return _clock_action_response(request, profile, message, level="success" if started else "error", status=200 if started else 409)


@login_required
@require_POST
def break_start(request, pk):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    started = _mutate_break(profile, pk, start=True)
    message = "Pause gestartet." if started else "Deine Pause läuft bereits."
    return _clock_action_response(request, profile, message, level="success" if started else "error", status=200 if started else 409)


@login_required
@require_POST
def break_end(request, pk):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    ended = _mutate_break(profile, pk, start=False)
    message = "Pause beendet – Arbeitszeit läuft weiter." if ended else "Es läuft keine Pause."
    return _clock_action_response(request, profile, message, level="success" if ended else "error", status=200 if ended else 409)


@login_required
@require_POST
def clock_out(request, pk):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    entry, form, state = _clock_out_locked(profile, pk, request.POST)
    if entry is None:
        return _clock_action_response(request, profile, "Dieser Zeiteintrag wurde bereits beendet.", level="error", status=409)
    if state is False:
        message = "; ".join(error for errors in form.errors.values() for error in errors) or "Bitte prüfe die Endzeit."
        if is_htmx(request):
            response = _clock_card_partial(request, profile, form=form, error=message)
            response.status_code = 422
            return add_toast_trigger(response, message, level="error")
        messages.error(request, message)
        return redirect(request.POST.get("next") or "timekeeping_overview")
    message = "Schicht war 0 Min. lang und wurde nicht gespeichert." if state == "discarded" else "Feierabend gespeichert."
    return _clock_action_response(request, profile, message)


@login_required
@staff_required
def employee_time_detail(request, pk):
    from apps.users.models import EmployeeProfile

    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    year, month = selected_month(request)
    months, totals = year_summary(employee, year)
    selected = months[month - 1]
    entries = list(month_entries(employee, year, month))
    daily_totals = _daily_summary(employee, entries, year, month)
    month_names = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
    return render(request, "timekeeping/employee_detail.html", {
        "employee": employee, "year": year, "month": month, "month_name": month_names[month - 1],
        "months": [{"number": i + 1, "name": month_names[i], "summary": row} for i, row in enumerate(months)],
        "summary": selected, "totals": totals, "ytd_balance": year_to_date_balance(employee, year, min(month, timezone.localdate().month) if year == timezone.localdate().year else 12),
        "entries": entries, "daily_totals": daily_totals,
        "years": range(timezone.localdate().year - 3, timezone.localdate().year + 2),
    })


@login_required
def time_entry_create(request):
    drawer_mode = is_drawer_request(request)
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    if is_simple_mode_user(request.user):
        form = SimpleTimeEntryForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            form.save(profile)
            messages.success(request, "Arbeitszeit wurde nachgetragen.")
            return redirect("timekeeping_overview")
        return render(request, "timekeeping/simple_entry_form.html", {"form": form})
    employee_initial = None
    if request.user.is_staff:
        employee_id = request.GET.get("employee", "")
        if employee_id.isdecimal():
            from apps.users.models import EmployeeProfile

            employee_initial = EmployeeProfile.objects.filter(pk=int(employee_id)).first()
    form = TimeEntryForm(
        request.POST or None,
        initial={"employee": employee_initial} if employee_initial else None,
        employee=profile if not request.user.is_staff else None,
    )
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        if not request.user.is_staff:
            entry.employee = profile
        entry.save()
        form.save_m2m()
        messages.success(request, "Stempelzeit angelegt.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("timekeeping_overview"))
        next_url = request.GET.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("timekeeping_overview")
    template = "timekeeping/_entry_form_drawer.html" if drawer_mode else "timekeeping/entry_form.html"
    return render(request, template, {"form": form, "title": "Arbeitszeit manuell eintragen", "drawer_mode": drawer_mode})


@login_required
def time_entry_edit(request, pk):
    drawer_mode = is_drawer_request(request)
    profile = getattr(request.user, "profile", None)
    if profile is None:
        raise Http404("Für diesen Benutzer existiert kein Mitarbeiterprofil.")
    entries = TimeEntry.objects.all() if request.user.is_staff else TimeEntry.objects.filter(employee=profile)
    entry = get_object_or_404(entries, pk=pk)
    form = TimeEntryForm(request.POST or None, instance=entry, employee=profile if not request.user.is_staff else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Arbeitszeit gespeichert.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("timekeeping_overview"))
        return redirect("timekeeping_overview")
    template = "timekeeping/_entry_form_drawer.html" if drawer_mode else "timekeeping/entry_form.html"
    return render(request, template, {"form": form, "title": "Arbeitszeit bearbeiten", "drawer_mode": drawer_mode})


@staff_required
@require_POST
def time_entry_delete(request, pk):
    get_object_or_404(TimeEntry, pk=pk).delete()
    messages.success(request, "Stempelzeit gelöscht.")
    return redirect("timekeeping_overview")
