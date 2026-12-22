from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.conf import settings
from django.contrib.auth.views import PasswordChangeView, PasswordResetView, PasswordResetDoneView, PasswordResetConfirmView, PasswordResetCompleteView
import json
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.db import transaction, IntegrityError
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_http_methods, require_POST
from datetime import date
import re

from apps.common.captcha import verify_cap_token
from apps.common.context_processors import is_simple_mode_user
from apps.common.htmx import drawer_redirect_response, is_drawer_request
from apps.common.models import GlobalSettings, PushSubscription
from .forms import AvailabilityPeriodsForm, EmployeeForm, ProfileNotificationForm, SKILL_CODES, StaffAvailabilityPeriodForm, WeeklyHoursChangeForm
from .models import CustomUser, EmployeeProfile, WeeklyHoursChange


def login_view(request):
    """Login-Seite mit HTMX-Unterstützung."""
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        if not verify_cap_token(request.POST.get('cap-token', '')):
            error_message = 'Bitte bestätige kurz die Sicherheitsprüfung (Captcha).'
            if request.headers.get('HX-Request'):
                from apps.common.htmx import render_oob_toast
                return HttpResponse(
                    render_oob_toast(error_message, level='error', request=request),
                    status=200,
                )
            messages.error(request, error_message)
            return render(request, 'account/login.html', status=401)

        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')

        user = authenticate(request, email=email, password=password)
        if user is not None:
            login(request, user)
            if request.headers.get('HX-Request'):
                return HttpResponse('', headers={'HX-Redirect': reverse_lazy('home')})
            return redirect('home')
        else:
            error_message = 'E-Mail oder Passwort ist falsch.'
            if request.headers.get('HX-Request'):
                from apps.common.htmx import render_oob_toast
                return HttpResponse(
                    render_oob_toast(error_message, level='error', request=request),
                    status=200,
                )
            messages.error(request, error_message)
            return render(request, 'account/login.html', status=401)

    return render(request, 'account/login.html')


def logout_view(request):
    """Logout mit Redirect zur Login-Seite."""
    logout(request)
    return redirect('login')


@login_required
def home_view(request):
    """Dashboard nach dem Login mit direkten Aktionen und Überblick."""
    from datetime import timedelta
    from django.utils import timezone
    from apps.absences.models import AbsenceRequest
    from apps.bookings.models import Booking
    from apps.roster.models import DailyShiftAssignment, MonthlyRoster
    from apps.roster.services import describe_shift_for_employee, get_shift_style
    from apps.timekeeping.views import open_entry_for

    from apps.absences.services import cleanup_orphaned_open_gaps
    cleanup_orphaned_open_gaps()
    today = timezone.localdate()
    profile = getattr(request.user, "profile", None)
    global_settings = GlobalSettings.load()

    upcoming_shifts = []
    if profile is not None:
        end_window = today + timedelta(days=6)
        visible_rosters = MonthlyRoster.objects.filter(
            status="READY",
        )
        if not request.user.is_staff:
            visible_rosters = visible_rosters.filter(is_published=True)
        roster_ids = list(visible_rosters.values_list("id", flat=True))
        if roster_ids:
            shifts = (
                DailyShiftAssignment.objects.filter(
                    roster_id__in=roster_ids,
                    employee=profile,
                    date__gte=today,
                    date__lte=end_window,
                )
                .order_by("date")
            )
            shifts = list(shifts)
            if profile.role_type == "FERIE":
                shifts = [shift for shift in shifts if (
                    shift.slot1 not in {"-", "F", ""} or shift.slot2 not in {"-", "F", ""}
                    or shift.has_m or profile.is_available_on(shift.date)
                )]
            if profile.role_type == "LEITUNG" and all(
                shift.slot1 in {"-", "F", ""} and shift.slot2 in {"-", "F", ""} for shift in shifts
            ):
                shifts = []
            for shift in shifts:
                desc = describe_shift_for_employee(shift.slot1, shift.slot2, shift.has_m, global_settings)
                upcoming_shifts.append({
                    "date": shift.date,
                    "display_code": shift.display_code,
                    "style_classes": get_shift_style(shift.slot1, shift.has_m, shift.slot2),
                    "headline": desc["headline"],
                    "is_today": shift.date == today,
                })

    from apps.absences.models import OpenShiftGap, ReplacementRequest
    my_replacement_requests = []
    open_gaps = []
    uncovered_gaps = []
    if profile is not None:
        my_replacement_requests = list(ReplacementRequest.objects.filter(employee=profile, status=ReplacementRequest.STATUS_PENDING).select_related("gap", "gap__original_employee").order_by("gap__date"))
    if request.user.is_staff:
        open_gaps = list(OpenShiftGap.objects.filter(status=OpenShiftGap.STATUS_OPEN, source_type="KR", date__gte=today).select_related("original_employee", "roster").prefetch_related("requests__employee").order_by("date"))
        uncovered_gaps = list(OpenShiftGap.objects.filter(status=OpenShiftGap.STATUS_OPEN, source_type="UNCOVERED", date__gte=today).prefetch_related("requests").order_by("date"))

    pending_requests = []
    my_absences = []
    upcoming_bookings = []
    if request.user.is_staff:
        pending_requests = list(
            AbsenceRequest.objects.filter(status="PENDING").exclude(absence_type="KR")
            .select_related("employee")
            .order_by("start_date", "id")[:8]
        )
        upcoming_bookings = list(
            Booking.objects.filter(end_date__gte=today)
            .select_related("group_profile")
            .order_by("start_date", "id")[:5]
        )
    elif profile is not None:
        my_absences = list(
            AbsenceRequest.objects.filter(employee=profile, end_date__gte=today).exclude(absence_type="KR")
            .order_by("start_date")[:5]
        )

    unacknowledged_sick_leaves = []
    if request.user.is_staff:
        unacknowledged_sick_leaves = list(
            AbsenceRequest.objects.filter(absence_type="KR", status="APPROVED", acknowledged_by_staff=False)
            .select_related("employee").order_by("-start_date", "-id")
        )

    template = "home/simple_dashboard.html" if is_simple_mode_user(request.user) else "home/dashboard.html"
    simple_upcoming_shifts = [
        shift for shift in upcoming_shifts
        if shift["display_code"] not in {"F", "-", "·", "U", "KR", "kr", "SC"}
    ]
    return render(request, template, {
        "today": today,
        "profile": profile,
        "open_time_entry": open_entry_for(profile) if profile is not None else None,
        "upcoming_shifts": upcoming_shifts,
        "simple_upcoming_shifts": simple_upcoming_shifts,
        "pending_requests": pending_requests,
        "my_absences": my_absences,
        "upcoming_bookings": upcoming_bookings,
        "my_replacement_requests": my_replacement_requests,
        "open_gaps": open_gaps,
        "uncovered_gaps": uncovered_gaps,
        "unacknowledged_sick_leaves": unacknowledged_sick_leaves,
    })


class CustomPasswordResetView(PasswordResetView):
    """Passwort-Reset mit E-Mail als USERNAME_FIELD."""
    template_name = 'account/password_reset_form.html'
    email_template_name = 'emails/password_reset_email.txt'
    html_email_template_name = 'emails/password_reset_email.html'
    subject_template_name = 'emails/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')

    def post(self, request, *args, **kwargs):
        if not verify_cap_token(request.POST.get('cap-token', '')):
            form = self.get_form()
            form.add_error(None, 'Bitte bestätige kurz die Sicherheitsprüfung (Captcha).')
            return self.render_to_response(self.get_context_data(form=form), status=400)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        self.extra_email_context = {
            'frontend_url': (getattr(settings, 'FRONTEND_URL', '') or '').rstrip('/'),
            'project_name': settings.SITE_NAME,
            'site_name': settings.SITE_NAME,
            'site_subtitle': settings.SITE_SUBTITLE,
            'org_name': settings.ORG_NAME,
            'imprint_url': settings.IMPRINT_URL,
            'privacy_contact_email': settings.PRIVACY_CONTACT_EMAIL,
            'privacy_hosting_info': settings.PRIVACY_HOSTING_INFO,
        }
        return super().form_valid(form)


class CustomPasswordChangeView(PasswordChangeView):
    template_name = "users/password_change.html"
    success_url = reverse_lazy("profile")


class CustomPasswordResetDoneView(PasswordResetDoneView):
    """Bestätigung nach Passwort-Reset-E-Mail."""
    template_name = 'account/password_reset_done.html'


class CustomPasswordResetConfirmView(PasswordResetConfirmView):
    """Neues Passwort eingeben."""
    template_name = 'account/password_reset_confirm.html'
    success_url = reverse_lazy('password_reset_complete')


class CustomPasswordResetCompleteView(PasswordResetCompleteView):
    """Passwort-Reset abgeschlossen."""
    template_name = 'account/password_reset_complete.html'


class InvitationConfirmView(PasswordResetConfirmView):
    """Einladung annehmen und eigenes Passwort festlegen."""
    template_name = 'account/invitation_confirm.html'
    success_url = reverse_lazy('login')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        target_name = ""
        if getattr(self, "user", None) is not None:
            profile = getattr(self.user, "profile", None)
            target_name = profile.short_name if profile is not None else (self.user.first_name or self.user.email)
        context["target_name"] = target_name
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            "Dein Passwort wurde festgelegt und dein Account ist jetzt aktiv. Du kannst dich nun anmelden.",
        )
        return response


def _send_employee_invitation(request, employee):
    from django.contrib.auth.tokens import default_token_generator
    from django.urls import reverse
    from django.utils import timezone
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from apps.common.services.mail import MailService

    email = (employee.user.email or "").strip()
    if email.lower().endswith(".invalid"):
        return "skipped_invalid"

    uid = urlsafe_base64_encode(force_bytes(employee.user.pk))
    token = default_token_generator.make_token(employee.user)
    invite_url = request.build_absolute_uri(
        reverse("invitation_confirm", kwargs={"uidb64": uid, "token": token})
    )
    ok = MailService.send_mail(
        to_email=email,
        subject=f"[{settings.SITE_NAME}] Deine Einladung",
        template_name="emails/invite_email.html",
        context={
            "invite_url": invite_url,
            "recipient_name": employee.short_name,
            "employee": employee,
        },
        user=employee.user,
    )
    if ok:
        employee.invitation_sent_at = timezone.now()
        employee.save(update_fields=["invitation_sent_at"])
        return "sent"
    return "failed"


def _staff_required(view):
    return user_passes_test(lambda user: user.is_authenticated and user.is_staff)(view)


@_staff_required
def availability_overview(request):
    import calendar
    from datetime import date

    from apps.bookings.models import Booking

    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
        if not 1 <= month <= 12 or not 1 <= year <= 9999:
            raise ValueError
    except (TypeError, ValueError):
        year, month = today.year, today.month

    days = [date(year, month, day) for day in range(1, calendar.monthrange(year, month)[1] + 1)]
    employees = list(EmployeeProfile.objects.select_related("user").filter(
        role_type="FERIE", user__is_active=True,
    ).order_by("short_name"))
    show_all = request.GET.get("show_all") == "1"
    show_past = request.GET.get("show_past") == "1"
    no_upcoming = []
    for employee in employees:
        employee.available_days = sum(employee.is_available_on(day) for day in days)
        employee.day_availability = [employee.is_available_on(day) for day in days]
        employee.periods = [
            {**period, "index": index}
            for index, period in enumerate(employee.availability_periods or [])
            if show_past or period.get("end", "") >= today.isoformat()
        ]
        employee.periods.sort(key=lambda period: (period.get("start", ""), period.get("end", "")))
        for period in employee.periods:
            for key in ("start", "end"):
                value = period.get(key, "")
                try:
                    period[key] = date.fromisoformat(value).strftime("%d.%m.%Y")
                except (TypeError, ValueError):
                    pass
        employee.has_upcoming_period = any(
            period.get("end", "") >= today.isoformat()
            for period in (employee.availability_periods or [])
        )
        if not employee.has_upcoming_period:
            no_upcoming.append(employee)
    matrix_employees = employees if show_all else [employee for employee in employees if employee.available_days > 0]

    bookings = Booking.objects.filter(start_date__lte=days[-1], end_date__gte=days[0]).select_related("group_profile")
    guests = []
    for day in days:
        active = [booking for booking in bookings if booking.start_date <= day <= booking.end_date]
        guests.append({
            "count": sum(booking.guest_count for booking in active),
            "groups": ", ".join((booking.group_profile.name if booking.group_profile else booking.custom_name) for booking in active),
        })

    previous_month = date(year, month, 1) - __import__("datetime").timedelta(days=1)
    next_month = date(year + (month == 12), month % 12 + 1, 1) if year < 9999 or month < 12 else date(year, month, 1)
    from apps.roster.services import GERMAN_MONTHS
    month_name = GERMAN_MONTHS[month]
    return render(request, "users/availability_overview.html", {
        "employees": employees, "matrix_employees": matrix_employees, "no_upcoming": no_upcoming,
        "days": days, "guests": guests,
        "year": year, "month": month, "month_name": month_name,
        "previous_month": previous_month, "next_month": next_month,
        "show_past": show_past, "show_all": show_all, "without_entries_count": len(employees) - len(matrix_employees),
    })


def _availability_overview_next(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    next_url = request.POST.get("next") or request.GET.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return reverse("availability_overview")


@_staff_required
@require_http_methods(["GET", "POST"])
def availability_period_create(request):
    drawer_mode = is_drawer_request(request)
    if request.method == "GET" and not drawer_mode:
        return redirect("availability_overview")

    form = StaffAvailabilityPeriodForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            employee = form.cleaned_data["employee"]
            periods = list(employee.availability_periods or [])
            periods.append({
                "start": form.cleaned_data["start"].isoformat(),
                "end": form.cleaned_data["end"].isoformat(),
            })
            employee.availability_periods = sorted(
                periods,
                key=lambda period: (period.get("start", ""), period.get("end", "")),
            )
            employee.save(update_fields=["availability_periods"])
            messages.success(request, f"Anwesenheitszeitraum für {employee.short_name} wurde eingetragen.")
            if drawer_mode:
                return drawer_redirect_response(request, reverse("availability_overview"))
            return redirect(_availability_overview_next(request))
        if not drawer_mode:
            messages.error(request, "Bitte prüfe Ferienhelfer und Zeitraum.")
            return redirect(_availability_overview_next(request))

    return render(request, "users/_availability_period_form_drawer.html", {
        "form": form,
        "next_url": _availability_overview_next(request),
    })


@_staff_required
@require_POST
def availability_period_delete(request, pk, period_index):
    employee = get_object_or_404(EmployeeProfile, pk=pk, role_type="FERIE")
    periods = list(employee.availability_periods or [])
    if period_index >= len(periods):
        from django.http import Http404

        raise Http404
    del periods[period_index]
    employee.availability_periods = periods
    employee.save(update_fields=["availability_periods"])
    messages.success(request, f"Anwesenheitszeitraum für {employee.short_name} wurde gelöscht.")
    return redirect(_availability_overview_next(request))


@_staff_required
def employee_list(request):
    from django.db.models import Q

    show_inactive = request.GET.get("show_inactive") == "1"
    role_filter = (request.GET.get("role") or "").strip()
    verification_filter = (request.GET.get("verification") or "").strip()
    if verification_filter not in {"verified", "unverified"}:
        verification_filter = ""
    search_query = (request.GET.get("q") or "").strip()
    sort_map = {"name": "name", "email": "email", "role": "role", "max_days": "max_days", "status": "status", "verified": "verified"}
    sort_key = request.GET.get("sort", "name")
    if sort_key not in sort_map:
        sort_key = "name"
    sort_dir = request.GET.get("dir", "asc")
    if sort_dir not in {"asc", "desc"}:
        sort_dir = "asc"
    employees = EmployeeProfile.objects.select_related("user").order_by("short_name")
    sort_fields = {"role": "role_type", "max_days": "max_days_month", "status": "user__is_active"}
    if sort_key in sort_fields:
        employees = employees.order_by(("" if sort_dir == "asc" else "-") + sort_fields[sort_key], "short_name")
    if not show_inactive:
        employees = employees.filter(user__is_active=True)
    if role_filter in {code for code, _ in EmployeeProfile.ROLE_CHOICES}:
        employees = employees.filter(role_type=role_filter)
    else:
        role_filter = ""
    if search_query:
        employees = employees.filter(
            Q(short_name__icontains=search_query) | Q(user__email__icontains=search_query)
        )
    employees_list = employees if isinstance(employees, list) else list(employees)
    if sort_key == "verified":
        employees_list.sort(key=lambda emp: emp.is_verified, reverse=(sort_dir == "desc"))
    elif sort_key == "name":
        employees_list.sort(key=lambda emp: emp.short_name.lower(), reverse=(sort_dir == "desc"))
    elif sort_key == "email":
        employees_list.sort(key=lambda emp: emp.user.email.lower(), reverse=(sort_dir == "desc"))
    if verification_filter == "verified":
        employees_list = [emp for emp in employees_list if emp.is_verified]
    elif verification_filter == "unverified":
        employees_list = [emp for emp in employees_list if not emp.is_verified]

    unverified_active_count = sum(
        1 for emp in EmployeeProfile.objects.select_related("user").filter(user__is_active=True)
        if not emp.is_verified
    )

    return render(request, "users/employee_list.html", {
        "employees": employees_list,
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "show_inactive": show_inactive,
        "selected_role": role_filter,
        "selected_verification": verification_filter,
        "search_query": search_query,
        "role_choices": EmployeeProfile.ROLE_CHOICES,
        "unverified_active_count": unverified_active_count,
        "has_active_filters": bool(show_inactive or role_filter or search_query or verification_filter),
    })


@_staff_required
def employee_detail(request, pk):
    from apps.absences.models import AbsenceRequest
    from apps.timekeeping.views import month_entries, open_entry_for
    from .forms import PREFERENCE_LEVELS, SKILL_CHOICES, WEEKDAY_CHOICES

    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    hours_change_form = WeeklyHoursChangeForm(employee=employee)
    if request.method == "POST" and "add_weekly_hours_change" in request.POST:
        hours_change_form = WeeklyHoursChangeForm(request.POST, employee=employee)
        if hours_change_form.is_valid():
            hours_change = hours_change_form.save(commit=False)
            hours_change.employee = employee
            hours_change.save()
            messages.success(request, "Geplante Wochenstundenänderung gespeichert.")
            return redirect("employee_detail", pk=employee.pk)
    today = timezone.localdate()

    entries = list(month_entries(employee, today.year, today.month))
    month_hours = round(sum(entry.hours_worked for entry in entries), 2)
    open_entry = open_entry_for(employee)

    absences = list(
        AbsenceRequest.objects.filter(
            employee=employee,
            end_date__gte=today,
            status__in=["PENDING", "APPROVED"],
        ).order_by("start_date", "id")
    )

    skill_labels = dict(SKILL_CHOICES)
    pref_labels = dict(PREFERENCE_LEVELS)
    prefs = employee.preferences or {}
    skill_items = [
        {
            "code": code,
            "label": skill_labels.get(code, code),
            "preference": pref_labels.get(prefs.get(code, 0), f"Stufe {prefs.get(code, 0)}"),
            "cost": prefs.get(code, 0),
        }
        for code in (employee.skills or [])
    ]

    weekday_labels = dict(WEEKDAY_CHOICES)
    allowed_weekday_names = [
        weekday_labels[day]
        for day in sorted(employee.allowed_weekdays or [])
        if day in weekday_labels
    ]

    upcoming_availability = sorted(
        (
            period for period in (employee.availability_periods or [])
            if period.get("end", "") >= today.isoformat()
        ),
        key=lambda period: (period.get("start", ""), period.get("end", "")),
    )

    return render(request, "users/employee_detail.html", {
        "employee": employee,
        "is_minor": employee.is_minor_on(today),
        "today": today,
        "month_hours": month_hours,
        "open_entry": open_entry,
        "absences": absences,
        "skill_items": skill_items,
        "allowed_weekday_names": allowed_weekday_names,
        "upcoming_availability": upcoming_availability,
        "hours_change_form": hours_change_form,
        "hours_changes": employee.hours_changes.order_by("effective_from"),
    })


@_staff_required
@require_POST
def weekly_hours_change_delete(request, pk, change_pk):
    employee = get_object_or_404(EmployeeProfile, pk=pk)
    change = get_object_or_404(WeeklyHoursChange, pk=change_pk, employee=employee)
    change.delete()
    messages.success(request, "Geplante Wochenstundenänderung gelöscht.")
    return redirect("employee_detail", pk=employee.pk)


TEAM_IMPORT_PROMPT = '''Antworte ausschließlich als JSON-Array [ {...}, {...} ] ohne Erklärtext oder Markdown. Je Person:
- short_name (String, Pflicht, max. 20 Zeichen); email (gültige E-Mail, Pflicht). Fehlt im Text für eine Person noch die E-Mail-Adresse, erzeuge einen gültigen Platzhalter wie <name>@example.invalid (kleingeschrieben, ohne Leerzeichen/Umlaute), damit der Import trotzdem klappt.
- role_type (Pflicht: "FSJ" (FSJ/BFD 100%), "AZUBI" (Auszubildende), "CHEF" (Küchenchefin/Ausbilderin), "FEST" (Festangestellt), "PART_TIME" (Teilzeit/Halbtags), "FERIE" (Ferienhelfer/Ehemalige), "MINI" (Minijobber), "LEITUNG" (Hausvater/Verwaltung), "ORT" (Gemeinde-/Ortshelfer auf Abruf))
- skills (optional: Array aus "KL" (Küchenleitung), "K" (Küche), "FD" (Frühdienst), "S" (Spüler), "H" (Hausputz), "HR" (Hausrunde/Bäder), "HL" (Hausputzleitung), "P" (Projekt / Hausmeister), "P_gruen" (Projekt / Ausbildung), "W" (Wäsche), "B" (Büro))
- can_m (Boolean, Standard false); only_half_day (Boolean, Standard false)
- weekly_hours (Zahl, z.B. 40, 32, 20 oder 0 bei MINI/FERIE/LEITUNG/ORT)
- annual_vacation_days (Ganzzahl, z.B. 26 oder 0 bei MINI/FERIE/LEITUNG/ORT)
- max_days_month (Ganzzahl, Standard 22, bei Minijob z.B. 6); max_consecutive_days (Ganzzahl, Standard 5)
- allowed_weekdays (Array 0..6, 0=Montag bis 6=Sonntag, Standard [0,1,2,3,4,5,6])
- birth_date (YYYY-MM-DD oder null)
Beispiel: [{"short_name":"Anna","email":"anna@example.org","role_type":"FSJ","skills":["K","H"],"can_m":false,"only_half_day":false,"weekly_hours":40,"annual_vacation_days":26,"max_days_month":22,"max_consecutive_days":5,"allowed_weekdays":[0,1,2,3,4,5,6],"birth_date":null}]'''


def _parse_team_import(raw):
    text = re.sub(r"```(?:json)?\\s*|```", "", raw, flags=re.IGNORECASE).strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise ValueError("Kein JSON-Array gefunden.")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, list) or not data:
        raise ValueError("Erwartet wird ein nicht-leeres JSON-Array.")
    roles = {value for value, _ in EmployeeProfile.ROLE_CHOICES}
    rows, seen = [], set()
    for i, item in enumerate(data, 1):
        def invalid(message):
            raise ValueError(f"Eintrag {i}: {message}")
        if not isinstance(item, dict): invalid("erwartet wird ein Objekt.")
        name, email, role = item.get("short_name"), item.get("email"), item.get("role_type")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 20: invalid("short_name muss 1 bis 20 Zeichen lang sein.")
        if not isinstance(email, str): invalid("gültige E-Mail-Adresse erforderlich.")
        email = email.strip().lower()
        try: validate_email(email)
        except ValidationError: invalid("ungültige E-Mail-Adresse.")
        if role not in roles: invalid("ungültige role_type.")
        skills = item.get("skills", [])
        if not isinstance(skills, list) or any(not isinstance(s, str) or s not in SKILL_CODES for s in skills): invalid("ungültige skills.")
        def number(key, default, integer=False):
            value = item.get(key, default)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (integer and not isinstance(value, int)): invalid(f"ungültiger Wert für {key}.")
            return value
        def boolean(key):
            value = item.get(key, False)
            if not isinstance(value, bool): invalid(f"{key} muss Boolean sein.")
            return value
        weekdays = item.get("allowed_weekdays", list(range(7)))
        if not isinstance(weekdays, list) or any(type(d) is not int or d not in range(7) for d in weekdays) or len(set(weekdays)) != len(weekdays): invalid("ungültige allowed_weekdays.")
        birth = item.get("birth_date")
        if birth is not None:
            try:
                if date.fromisoformat(birth).isoformat() != birth: raise ValueError
            except (TypeError, ValueError): invalid("birth_date muss YYYY-MM-DD oder null sein.")
        key = email.casefold()
        duplicate = key in seen or CustomUser.objects.filter(email__iexact=email).exists()
        seen.add(key)
        rows.append({"short_name": name.strip(), "email": email, "role_type": role, "skills": skills,
            "can_m": boolean("can_m"), "only_half_day": boolean("only_half_day"), "weekly_hours": number("weekly_hours", 40),
            "annual_vacation_days": number("annual_vacation_days", 26, True), "max_days_month": number("max_days_month", 22, True),
            "max_consecutive_days": number("max_consecutive_days", 5, True), "allowed_weekdays": sorted(weekdays),
            "birth_date": birth, "duplicate": duplicate, "selected": not duplicate})
    return rows


@_staff_required
def employee_import(request):
    rows, error = [], ""
    if request.method == "POST":
        if request.POST.get("action") == "preview":
            try:
                rows = _parse_team_import(request.POST.get("json_text", ""))
                request.session["team_import_rows"] = [{k: v for k, v in row.items() if k != "duplicate"} for row in rows]
            except (ValueError, json.JSONDecodeError) as exc:
                error = f"JSON konnte nicht geprüft werden: {exc}"
        elif request.POST.get("action") == "import":
            stored = request.session.get("team_import_rows", [])
            selected, staff_rows = set(request.POST.getlist("selected")), set(request.POST.getlist("staff"))
            eligible = [(i, row) for i, row in enumerate(stored) if str(i) in selected and not row.get("duplicate")]
            try:
                with transaction.atomic():
                    for i, row in eligible:
                        if CustomUser.objects.filter(email__iexact=row["email"]).exists():
                            raise ValueError("E-Mail wurde zwischenzeitlich bereits angelegt.")
                        user = CustomUser.objects.create_user(email=row["email"], password=None, is_staff=str(i) in staff_rows, is_superuser=False, is_active=True)
                        user.set_unusable_password()
                        user.save(update_fields=["password"])
                        EmployeeProfile.objects.create(user=user, **{k: row[k] for k in (
                            "short_name", "birth_date", "role_type", "skills", "can_m", "only_half_day", "weekly_hours",
                            "annual_vacation_days", "max_days_month", "max_consecutive_days", "allowed_weekdays")})
            except (ValueError, IntegrityError) as exc:
                messages.error(request, f"Import fehlgeschlagen: {exc}")
                return redirect("employee_import")
            request.session.pop("team_import_rows", None)
            messages.success(request, f"{len(eligible)} Mitarbeitende importiert.")
            return redirect("employee_list")
    return render(request, "users/employee_import.html", {"prompt": TEAM_IMPORT_PROMPT, "rows": rows, "error": error, "json_text": request.POST.get("json_text", "")})


EMPLOYEE_FORM_TAB_FIELDS = {
    "assignment": {
        "skills", "preferences", "can_m", "only_half_day", "simple_mode",
        "allowed_weekdays", "availability_periods", "slot_preferences",
    },
    "work": {
        "weekly_hours", "weekly_hours_changes", "annual_vacation_days",
        "max_days_month", "max_consecutive_days", "employment_start_date",
        "employment_end_date",
    },
    "account": {"short_name", "birth_date", "email", "role_type", "is_staff"},
}


def _employee_form_tab_state(form, is_create):
    default_tab = "account" if is_create else "assignment"
    errors = form.errors
    error_tabs = {
        tab for tab, fields in EMPLOYEE_FORM_TAB_FIELDS.items()
        if any(field in errors for field in fields)
    }
    field_to_tab = {
        field: tab for tab, fields in EMPLOYEE_FORM_TAB_FIELDS.items() for field in fields
    }
    active_tab = next(
        (field_to_tab[field] for field in form.fields if field in errors and field in field_to_tab),
        default_tab,
    )
    return {"employee_active_tab": active_tab, "employee_tabs_with_errors": error_tabs}


@_staff_required
def employee_create(request):
    drawer_mode = is_drawer_request(request)
    form = EmployeeForm(request.POST or None, request_user=request.user, is_create=True)
    if request.method == "POST" and form.is_valid():
        employee = form.save()
        status = _send_employee_invitation(request, employee)
        if status == "sent":
            messages.success(
                request,
                f"{employee.short_name} wurde angelegt und eine Einladung an {employee.user.email} gesendet.",
            )
        elif status == "skipped_invalid":
            messages.warning(
                request,
                f"{employee.short_name} wurde angelegt. Da {employee.user.email} auf .invalid endet, wurde keine Einladung gesendet.",
            )
        else:
            messages.warning(
                request,
                f"{employee.short_name} wurde angelegt, aber die Einladungs-E-Mail konnte nicht gesendet werden.",
            )
        if drawer_mode:
            return drawer_redirect_response(request, reverse("employee_list"))
        return redirect("employee_list")
    template = "users/_employee_form_drawer.html" if drawer_mode else "users/employee_form.html"
    context = {"form": form, "is_create": True, "drawer_mode": drawer_mode}
    context.update(_employee_form_tab_state(form, is_create=True))
    return render(request, template, context)


@_staff_required
def employee_edit(request, pk):
    drawer_mode = is_drawer_request(request)
    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    form = EmployeeForm(
        request.POST or None,
        instance=employee,
        user_instance=employee.user,
        request_user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Mitarbeiterdaten wurden gespeichert.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("employee_list"))
        return redirect("employee_list")
    template = "users/_employee_form_drawer.html" if drawer_mode else "users/employee_form.html"
    context = {
        "form": form, "employee": employee, "is_create": False,
        "can_be_deleted": employee.can_be_deleted(request.user),
        "drawer_mode": drawer_mode,
    }
    context.update(_employee_form_tab_state(form, is_create=False))
    return render(request, template, context)


@_staff_required
def employee_delete(request, pk):
    from django.http import HttpResponseNotAllowed
    from apps.common.htmx import add_toast_trigger, is_htmx

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    if not employee.can_be_deleted(request.user):
        message = "Mitarbeiter hat bereits Schichten, Zeiten oder Abwesenheiten – bitte stattdessen ‚Deaktivieren‘, um die Historie zu schützen."
        if is_htmx(request):
            return add_toast_trigger(HttpResponse("", status=409), message, level="error")
        messages.error(request, message)
        return redirect("employee_edit", pk=pk)
    name = employee.short_name
    employee.user.delete()
    message = f"{name} wurde endgültig gelöscht."
    if is_htmx(request):
        return add_toast_trigger(HttpResponse("", status=200, headers={"HX-Reswap": "none"}), message)
    messages.success(request, message)
    return redirect("employee_list")


@_staff_required
def employee_toggle_active(request, pk):
    from django.views.decorators.http import require_POST
    if request.method != "POST":
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["POST"] )
    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    employee.user.is_active = not employee.user.is_active
    employee.user.save(update_fields=["is_active"])
    message = f"{employee.short_name} wurde {'aktiviert' if employee.user.is_active else 'deaktiviert'}."
    from apps.common.htmx import add_toast_trigger, is_htmx
    from django.utils.http import url_has_allowed_host_and_scheme
    if is_htmx(request):
        response = render(request, "users/_employee_row.html", {"employee": employee})
        return add_toast_trigger(response, message)
    messages.success(request, message)
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect("employee_list")


@_staff_required
def employee_resend_invitation(request, pk):
    if request.method != "POST":
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["POST"])
    employee = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=pk)
    if employee.is_verified:
        message = f"{employee.short_name} ist bereits verifiziert."
        level = "info"
    else:
        status = _send_employee_invitation(request, employee)
        if status == "sent":
            message = f"Einladung an {employee.short_name} ({employee.user.email}) gesendet."
            level = "success"
        elif status == "skipped_invalid":
            message = f"Keine Einladung an {employee.short_name} gesendet (Platzhalter-Adresse .invalid)."
            level = "warning"
        else:
            message = f"Einladung an {employee.short_name} konnte nicht gesendet werden."
            level = "error"
    from apps.common.htmx import add_toast_trigger, is_htmx
    if is_htmx(request):
        response = render(request, "users/_employee_row.html", {"employee": employee})
        return add_toast_trigger(response, message, level=level)
    getattr(messages, level)(request, message)
    return redirect("employee_list")


@_staff_required
def employee_resend_all_invitations(request):
    if request.method != "POST":
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["POST"])
    candidates = [
        emp
        for emp in EmployeeProfile.objects.select_related("user").filter(user__is_active=True).order_by("role_type", "short_name")
        if not emp.is_verified
    ]
    if not candidates:
        messages.info(request, "Keine offenen Einladungen für aktive Mitarbeitende vorhanden.")
        return redirect("employee_list")

    sent = 0
    skipped_invalid = 0
    failed = 0
    for employee in candidates:
        status = _send_employee_invitation(request, employee)
        if status == "sent":
            sent += 1
        elif status == "skipped_invalid":
            skipped_invalid += 1
        else:
            failed += 1

    parts = [f"{sent} Einladung(en) gesendet"]
    if skipped_invalid:
        parts.append(f"{skipped_invalid} Platzhalter (.invalid) übersprungen")
    if failed:
        parts.append(f"{failed} fehlgeschlagen")
    summary = ", ".join(parts) + "."
    if failed or (sent == 0 and skipped_invalid):
        messages.warning(request, summary)
    else:
        messages.success(request, summary)
    return redirect("employee_list")


@login_required
def profile_view(request):
    profile = getattr(request.user, "profile", None)
    if profile is None:
        messages.error(request, "Für deinen Benutzer existiert noch kein Mitarbeiterprofil.")
        return redirect("home")
    form = ProfileNotificationForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Deine Benachrichtigungseinstellungen wurden gespeichert.")
        return redirect("profile")
    return render(request, "users/profile.html", {
        "profile": profile,
        "form": form,
        "vapid_public_key": settings.VAPID_PUBLIC_KEY,
        "push_subscription_endpoints": list(
            PushSubscription.objects.filter(user=request.user).values_list("endpoint", flat=True)
        ),
    })


@login_required
@require_POST
def toggle_simple_mode(request):
    profile = getattr(request.user, "profile", None)
    if request.user.is_staff or profile is None:
        messages.error(request, "Der Ansichtswechsel ist nur für Mitarbeitende ohne Verwaltungsrechte verfügbar.")
        return redirect("home")

    profile.simple_mode = not profile.simple_mode
    profile.save(update_fields=["simple_mode"])
    message = "Zur einfachen Handy-Ansicht gewechselt." if profile.simple_mode else "Zur Vollansicht gewechselt."
    messages.success(request, message)

    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("home")


@login_required
def availability_periods_view(request):
    profile = get_object_or_404(EmployeeProfile, user=request.user, role_type="FERIE")
    today = timezone.localdate()
    periods = profile.availability_periods or []
    past_periods = [period for period in periods if period.get("end", "") < today.isoformat()]
    if request.method == "POST":
        form = AvailabilityPeriodsForm(request.POST)
    else:
        form = AvailabilityPeriodsForm(initial={
            "availability_periods": json.dumps(periods),
        })
    if request.method == "POST" and form.is_valid():
        editable_periods = [period for period in form.cleaned_data["availability_periods"] if period["end"] >= today.isoformat()]
        profile.availability_periods = past_periods + editable_periods
        profile.save(update_fields=["availability_periods"])
        messages.success(request, "Deine Anwesenheitszeiträume wurden gespeichert.")
        return redirect("availability_periods")
    return render(request, "users/availability_periods.html", {
        "form": form, "profile": profile, "past_periods": past_periods,
        "current_periods": [period for period in periods if period.get("end", "") >= today.isoformat()],
    })
