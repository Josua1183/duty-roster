import logging
import re
import threading
import json
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.urls import reverse
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from apps.common.services.mail import MailService
from django.utils import timezone

from apps.absences.models import AbsenceRequest, OpenShiftGap, ReplacementRequest
from apps.common.models import SchoolHoliday
from apps.roster.models import DailyShiftAssignment, MonthlyRoster
from apps.roster.services import GERMAN_MONTHS, GERMAN_WEEKDAYS
from apps.users.models import EmployeeProfile
from apps.common.services.solver_engine import _easter_sunday


BRAND = settings.SITE_NAME
logger = logging.getLogger(__name__)


def _dispatch(callback):
    def run():
        try:
            callback()
        except Exception:
            logger.exception("Fehler beim Versand einer Benachrichtigung")
        finally:
            connections.close_all()

    if "locmem" in settings.EMAIL_BACKEND or getattr(settings, "TESTING", False) or getattr(settings, "SYNC_EMAILS", False):
        run()
    else:
        transaction.on_commit(lambda: threading.Thread(target=run, daemon=True).start())


def _deliver(profile, subject, template, context, enabled=True):
    email = profile.user.email if profile and profile.user_id else ""
    if not enabled or not profile.user.is_active or not email or email.lower().endswith(".invalid"):
        return False
    return MailService.send_mail(email, f"[{BRAND}] {subject}", template, {"recipient_name": profile.short_name, **context}, user=profile.user)


def _send(profile, subject, body, enabled):
    return _deliver(profile, subject, "emails/notification.html", {"message": body}, enabled)


def _load_vapid_instance():
    raw_key = str(settings.VAPID_PRIVATE_KEY or "")
    raw_key = raw_key.replace("\\n", "\n")
    raw_key = re.sub(r'["\']', "", raw_key)
    if "BEGIN" in raw_key:
        pem_match = re.search(
            r"-----BEGIN\s+([A-Z0-9 ]+?)-----\s*(.*?)\s*-----END\s+([A-Z0-9 ]+?)-----",
            raw_key,
            re.DOTALL,
        )
        if pem_match:
            begin_label = " ".join(pem_match.group(1).split())
            key_data = re.sub(r"\s+", "", pem_match.group(2))
            end_label = " ".join(pem_match.group(3).split())
            raw_key = f"-----BEGIN {begin_label}-----\n{key_data}\n-----END {end_label}-----"
        return Vapid.from_pem(raw_key.encode("utf-8"))
    raw_key = re.sub(r"\s+", "", raw_key)
    return Vapid.from_string(private_key=raw_key)


def send_push_to_user(user, title, body, url="/home/") -> int:
    if not settings.VAPID_PUBLIC_KEY or not settings.VAPID_PRIVATE_KEY:
        return 0

    subscriptions = user.push_subscriptions.all()
    if not subscriptions.exists():
        return 0

    try:
        vapid_instance = _load_vapid_instance()
    except Exception:
        logger.exception("VAPID-Schlüssel konnte nicht geladen werden")
        return 0

    delivered = 0
    for subscription in subscriptions:
        vapid_claims = {"sub": settings.VAPID_ADMIN_EMAIL}
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=json.dumps({"title": title, "body": body, "url": url}),
                vapid_private_key=vapid_instance,
                vapid_claims=vapid_claims,
                ttl=86400,
                timeout=5,
            )
            delivered += 1
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            response = getattr(exc, "response", None)
            error_details = f"{exc} {getattr(response, 'text', '')}".lower()
            expired_or_invalid = any(
                marker in error_details
                for marker in ("expired", "invalid subscription", "invalidregistration", "notregistered", "not registered")
            )
            if status_code in (404, 410) or expired_or_invalid:
                subscription.delete()
            logger.warning("Web-Push an %s fehlgeschlagen (HTTP %s)", user, status_code)
        except Exception:
            logger.exception("Web-Push an %s konnte nicht gesendet werden", user)
    return delivered


def _push_then_email(profile, title, body, url, email_delivery, enabled=True):
    if not enabled:
        return False
    delivered = send_push_to_user(profile.user, title, body, url)
    if profile.prefer_push_over_email and delivered:
        return True
    return email_delivery()


def notify_roster_published(roster, triggered_by_user=None):
    subject = f"Dienstplan {GERMAN_MONTHS[roster.month]} {roster.year} veröffentlicht"
    push_url = reverse("monatsplan_ansicht", args=[roster.year, roster.month])
    url = settings.FRONTEND_URL.rstrip("/") + push_url
    profiles = list(EmployeeProfile.objects.select_related("user").filter(
        user__is_active=True, user__is_staff=False, email_on_roster_publish=True,
    ).exclude(user=triggered_by_user))
    def send_all():
        for profile in profiles:
            body = f"Der Dienstplan für {GERMAN_MONTHS[roster.month]} {roster.year} ist jetzt verfügbar."
            email_delivery = lambda: _deliver(profile, subject, "emails/roster_published.html", {"month_name": GERMAN_MONTHS[roster.month], "year": roster.year, "cta_link": url, "cta_label": "Dienstplan ansehen"})
            _push_then_email(profile, subject, body, push_url, email_delivery)
    _dispatch(send_all)


def notify_sick_leave_reported(absence):
    profiles = list(EmployeeProfile.objects.select_related("user").filter(user__is_staff=True, user__is_active=True))
    push_url = reverse("sick_leave")
    url = settings.FRONTEND_URL.rstrip("/") + push_url
    subject = f"Neue Krankmeldung: {absence.employee.short_name}"
    def send_all():
        for profile in profiles:
            body = "Eine Krankmeldung wurde eingereicht."
            email_delivery = lambda: _deliver(profile, subject, "emails/sick_leave_reported.html", {"employee_name": absence.employee.short_name, "start_date": absence.start_date, "end_date": absence.end_date, "reason": absence.reason or "—", "cta_link": url, "cta_label": "Krankmeldung bearbeiten"})
            _push_then_email(profile, subject, body, push_url, email_delivery)
    _dispatch(send_all)


def notify_absence_decision(absence):
    if absence.absence_type == "KR":
        return
    state = "genehmigt" if absence.status == "APPROVED" else "abgelehnt"
    subject = f"Dein Antrag wurde {state}"
    body = f"Dein Antrag für {absence.get_absence_type_display()} vom {absence.start_date:%d.%m.%Y} bis {absence.end_date:%d.%m.%Y} wurde {state}."
    push_url = reverse("absence_board")
    enabled = absence.employee.email_on_absence_decision
    email_delivery = lambda: _deliver(absence.employee, subject, "emails/absence_decision.html", {"state": state, "absence_type": absence.get_absence_type_display(), "start_date": absence.start_date, "end_date": absence.end_date}, enabled)
    _dispatch(lambda: _push_then_email(absence.employee, subject, body, push_url, email_delivery, enabled))


def notify_replacement_request(request):
    gap = request.gap
    push_url = reverse("replacement_magic", args=[request.token])
    url = settings.FRONTEND_URL.rstrip("/") + push_url
    original_employee = gap.original_employee.short_name if gap.original_employee_id else "eine ungedeckte Schicht"
    subject = f"Ersatzanfrage am {gap.date:%d.%m.%Y}"
    body = f"Kannst du am {gap.date:%d.%m.%Y} ({gap.display_shift}) einspringen?"
    enabled = request.employee.email_on_replacement_request
    email_delivery = lambda: _deliver(request.employee, subject, "emails/replacement_request.html", {"date": gap.date, "shift": gap.display_shift, "original_employee": original_employee, "cta_link": url, "cta_label": "Antworten"}, enabled)
    _dispatch(lambda: _push_then_email(request.employee, subject, body, push_url, email_delivery, enabled))


def notify_replacement_expired(request):
    _dispatch(lambda: _send(request.employee, "Hat sich erledigt – vielen Dank trotzdem!", f"Der Einsatz am {request.gap.date:%d.%m.%Y} ({request.gap.display_shift}) wurde bereits übernommen. Vielen Dank für deine Bereitschaft!", request.employee.email_on_replacement_request))


def send_weekly_summaries(today=None):
    today = today or timezone.localdate()
    monday = today + timedelta(days=7 - today.weekday())
    sunday = monday + timedelta(days=6)
    roster_ids = MonthlyRoster.objects.filter(status="READY", is_published=True).values_list("id", flat=True)
    shifts = DailyShiftAssignment.objects.filter(roster_id__in=roster_ids, date__range=(monday, sunday)).select_related("employee", "employee__user").order_by("date")
    by_employee = {}
    for shift in shifts:
        by_employee.setdefault(shift.employee_id, []).append(shift)
    sent = 0
    for profile in EmployeeProfile.objects.select_related("user").filter(user__is_active=True, email_weekly_summary=True):
        entries = by_employee.get(profile.pk, [])
        context = {"monday": monday, "sunday": sunday, "shifts": entries, "recipient_name": profile.short_name}
        subject = "Deine Schichten für die kommende Woche"
        body = f"Für die Woche vom {monday:%d.%m.} bis {sunday:%d.%m.} hast du {len(entries)} Schichten."
        if _push_then_email(
            profile,
            subject,
            body,
            reverse("home"),
            lambda: _deliver(profile, subject, "emails/weekly_summary.html", context),
        ):
            sent += 1
    return sent


def required_skills(gap):
    slots = [gap.missing_slot1, gap.missing_slot2]
    return {slot for slot in slots if slot not in ("", "-", "P", "F", "U", "KR", "SC")}


def is_working_assignment(shift):
    return any(code not in ("", "-", "F", "U", "KR") for code in (shift.slot1, shift.slot2))


def consecutive_work_days_valid(employee, date):
    if employee.max_consecutive_days < 1:
        return False
    shifts = list(DailyShiftAssignment.objects.filter(employee=employee, date__range=(date - timedelta(days=employee.max_consecutive_days), date + timedelta(days=employee.max_consecutive_days))))
    working = {shift.date for shift in shifts if is_working_assignment(shift)}
    # Candidate makes this date a workday; enforce maximum continuous run across the date.
    working.add(date)
    start = end = 0
    cursor = date - timedelta(days=1)
    while cursor in working:
        start += 1; cursor -= timedelta(days=1)
    cursor = date + timedelta(days=1)
    while cursor in working:
        end += 1; cursor += timedelta(days=1)
    return start + 1 + end <= employee.max_consecutive_days


def weekly_work_days_valid(employee, date):
    """Return whether assigning ``date`` keeps the employee at five workdays or fewer that week."""
    week_start = date - timedelta(days=date.weekday())
    week_end = week_start + timedelta(days=6)
    working_days = {
        shift.date
        for shift in DailyShiftAssignment.objects.filter(employee=employee, date__range=(week_start, week_end))
        if is_working_assignment(shift)
    }
    working_days.add(date)
    return len(working_days) <= 5


def _add_slot_preference_hints(candidates, day, missing_morning=True, missing_afternoon=True):
    if not candidates:
        return candidates
    school_holiday = SchoolHoliday.is_holiday(day)
    for employee in candidates:
        hints = []
        for preference in employee.slot_preferences.all():
            if preference.weekday != day.weekday():
                continue
            if preference.pause_in_school_holidays and school_holiday:
                continue
            relevant = preference.part_of_day == "FULL" or (
                preference.part_of_day == "MORNING" and missing_morning
            ) or (
                preference.part_of_day == "AFTERNOON" and missing_afternoon
            )
            if relevant:
                hint = preference.reason.strip() or preference.get_part_of_day_display()
                if hint not in hints:
                    hints.append(hint)
        employee.slot_preference_hint = ", ".join(hints)
    return candidates


def replacement_candidates(gap):
    candidates = []
    missing_morning = gap.missing_m or gap.missing_slot1 not in ("", "-", "F")
    missing_afternoon = gap.missing_slot2 not in ("", "-", "F")
    # Open assignments may be persisted as explicit F rows; absence codes are also unavailable.
    for employee in EmployeeProfile.objects.filter(user__is_active=True).exclude(pk=gap.original_employee_id).select_related("user").prefetch_related("slot_preferences"):
        assignment = DailyShiftAssignment.objects.filter(roster=gap.roster, employee=employee, date=gap.date).first()
        slot1, slot2 = (assignment.slot1, assignment.slot2) if assignment else ("F", "-")
        if slot1 not in ("F", "-") or slot2 not in ("F", "-"):
            continue
        if gap.date.weekday() not in employee.allowed_weekdays or not employee.is_available_on(gap.date):
            continue
        if employee.is_minor_on(gap.date):
            if (gap.date.month, gap.date.day) in {(1, 1), (5, 1), (12, 25)} or gap.date == _easter_sunday(gap.date.year):
                continue
            if (gap.date.month, gap.date.day) in {(12, 24), (12, 31)} and gap.missing_slot2 not in ("", "-", "F"):
                continue
        if not required_skills(gap).issubset(set(employee.skills)):
            continue
        if employee.role_type == "ORT":
            candidates.append(employee)
            continue
        if gap.missing_m and not employee.can_m:
            continue
        if employee.role_type == "MINI":
            from calendar import monthrange
            from datetime import date as date_value
            month_start = date_value(gap.date.year, gap.date.month, 1)
            month_end = date_value(gap.date.year, gap.date.month, monthrange(gap.date.year, gap.date.month)[1])
            count = sum(is_working_assignment(shift) for shift in DailyShiftAssignment.objects.filter(employee=employee, date__range=(month_start, month_end)))
            if count >= employee.max_days_month:
                continue
        if not consecutive_work_days_valid(employee, gap.date):
            continue
        if not weekly_work_days_valid(employee, gap.date):
            continue
        candidates.append(employee)
    return _add_slot_preference_hints(candidates, gap.date, missing_morning, missing_afternoon)


def uncovered_candidates(roster, day, code):
    candidates = []
    assignment_rows = list(DailyShiftAssignment.objects.filter(roster=roster, date=day))
    for employee in EmployeeProfile.objects.filter(user__is_active=True).select_related("user").prefetch_related("slot_preferences"):
        if code not in employee.skills or day.weekday() not in employee.allowed_weekdays or not employee.is_available_on(day):
            continue
        assignment = next((row for row in assignment_rows if row.employee_id == employee.pk), None)
        if assignment and (assignment.slot1 not in ("F", "-") or assignment.slot2 not in ("F", "-")):
            continue
        if employee.role_type == "ORT":
            candidates.append(employee)
        elif employee.role_type in {"FEST", "MINI", "FSJ", "PART_TIME", "AZUBI"} and weekly_work_days_valid(employee, day):
            candidates.append(employee)
    return _add_slot_preference_hints(candidates, day)


def direct_assignment_candidates(gap, staff_profile=None):
    """Eligible staff/self-service and LEITUNG candidates for an immediate gap assignment."""
    candidates = []
    for employee in EmployeeProfile.objects.filter(user__is_active=True).exclude(pk=gap.original_employee_id).select_related("user").prefetch_related("slot_preferences"):
        if employee != staff_profile and employee.role_type != "LEITUNG":
            continue
        assignment = DailyShiftAssignment.objects.filter(roster=gap.roster, employee=employee, date=gap.date).first()
        if assignment and is_working_assignment(assignment):
            continue
        if assignment and any(code in ("U", "KR", "SC") for code in (assignment.slot1, assignment.slot2)):
            continue
        if gap.date.weekday() not in employee.allowed_weekdays or not employee.is_available_on(gap.date):
            continue
        if AbsenceRequest.objects.filter(
            employee=employee,
            status="APPROVED",
            absence_type__in=["U", "KR", "SC"],
            start_date__lte=gap.date,
            end_date__gte=gap.date,
        ).exists():
            continue
        if not required_skills(gap).issubset(set(employee.skills)) or (gap.missing_m and not employee.can_m):
            continue
        candidates.append(employee)
    missing_morning = gap.missing_m or gap.missing_slot1 not in ("", "-", "F")
    missing_afternoon = gap.missing_slot2 not in ("", "-", "F")
    return _add_slot_preference_hints(candidates, gap.date, missing_morning, missing_afternoon)


def project_candidates(gap):
    result = []
    for employee in EmployeeProfile.objects.filter(user__is_active=True).exclude(pk=gap.original_employee_id):
        assignment = DailyShiftAssignment.objects.filter(roster=gap.roster, employee=employee, date=gap.date).first()
        if not assignment or not (assignment.slot1 == "P" and assignment.slot2 == "P"):
            continue
        if not required_skills(gap).issubset(set(employee.skills)) or (gap.missing_m and not employee.can_m):
            continue
        result.append(employee)
    return result
