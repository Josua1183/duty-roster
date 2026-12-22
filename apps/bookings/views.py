from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .forms import BookingForm, BookingHistoryForm, BookingLinkFormSet, GroupProfileForm, PastStayForm
from .models import Booking, GroupProfile, PastStay

import datetime
import json
from django.db import IntegrityError, transaction, models
from apps.common.htmx import drawer_redirect_response, is_drawer_request

staff_required = user_passes_test(lambda user: user.is_authenticated and user.is_staff)


@staff_required
@require_POST
def booking_quick_create(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
        start_date = datetime.date.fromisoformat(str(payload.get("start_date", "")))
        end_date = datetime.date.fromisoformat(str(payload.get("end_date", "")))
        guests = int(payload.get("guest_count"))
        group_id = payload.get("group_id")
        group_name = str(payload.get("group_name", "")).strip()
        custom_name = str(payload.get("custom_name", "")).strip()
        arrival = str(payload.get("arrival_meal", ""))
        departure = str(payload.get("departure_meal", ""))
        info = str(payload.get("info_text", "")).strip()
        use_historical_recommendation = payload.get("use_historical_recommendation", True)
        if not isinstance(use_historical_recommendation, bool):
            raise ValueError("Invalid recommendation setting")
    except (ValueError, TypeError, UnicodeDecodeError, AttributeError):
        return JsonResponse({"ok": False, "error": "Ungültige Buchungsdaten."}, status=400)

    if end_date < start_date or guests < 0 or not start_date or len(info) > 255:
        return JsonResponse({"ok": False, "error": "Datum, Gästezahl oder Info ungültig."}, status=400)
    if arrival not in {"", "FR", "ME", "K&K", "AE"} or departure not in {"", "FR", "ME", "K&K", "AE"}:
        return JsonResponse({"ok": False, "error": "Mahlzeit ungültig."}, status=400)

    try:
        with transaction.atomic():
            group = None
            if group_id:
                group = GroupProfile.objects.get(pk=int(group_id))
            elif group_name:
                group, created = GroupProfile.objects.get_or_create(name=group_name)
            name = custom_name or (group.name if group else "Freizeit")
            if len(name) > 150:
                return JsonResponse({"ok": False, "error": "Gruppenname ist zu lang."}, status=400)
            booking = Booking.objects.create(
                group_profile=group, custom_name=name, start_date=start_date, end_date=end_date,
                guest_count=guests, arrival_meal=arrival or None,
                departure_meal=departure or None, info_text=info,
                use_historical_recommendation=use_historical_recommendation,
            )
    except (GroupProfile.DoesNotExist, ValueError, IntegrityError):
        return JsonResponse({"ok": False, "error": "Gruppe konnte nicht angelegt oder gefunden werden."}, status=400)
    return JsonResponse({"ok": True, "booking_id": booking.pk, "start_date": start_date.isoformat(),
                         "end_date": end_date.isoformat(), "guest_count": guests,
                         "group_name": name, "info_text": info})


@staff_required
@require_GET
def groups_for_quick_booking(request):
    return JsonResponse({"groups": [{"id": group.pk, "name": group.name, "aliases": group.aliases}
                                      for group in GroupProfile.objects.order_by("name")]})


@staff_required
@require_GET
def bookings_for_date(request):
    try:
        target = datetime.date.fromisoformat(request.GET.get("date", ""))
    except (ValueError, TypeError):
        return JsonResponse({"bookings": []}, status=400)
    return JsonResponse({"bookings": [{"id": b.pk, "name": b.custom_name, "start_date": b.start_date.isoformat(),
                                        "edit_url": f"/verwaltung/buchungen/{b.pk}/bearbeiten/",
                                        "links": list(b.links.values("title", "url"))}
                         for b in Booking.objects.filter(start_date__lte=target, end_date__gte=target).prefetch_related("links").order_by("start_date", "id")]})


@staff_required
@require_GET
def group_recommendation(request):
    group_id = request.GET.get("group")
    guests = request.GET.get("guests")
    if not group_id or not guests:
        return JsonResponse({"found": False})
    try:
        group = GroupProfile.objects.get(pk=int(group_id))
        target = int(guests)
    except (GroupProfile.DoesNotExist, ValueError):
        return JsonResponse({"found": False})
    recommendation = group.get_recommendation_for_guests(target)
    if not recommendation:
        return JsonResponse({"found": False})
    return JsonResponse({"found": True, **recommendation})


# Existing views follow.


@staff_required
def booking_list(request):
    from apps.roster.services import GERMAN_MONTHS

    sort_map = {"period": "period", "name": "name", "guests": "guests", "arrival": "arrival", "departure": "departure"}
    sort_key = request.GET.get("sort", "period")
    if sort_key not in sort_map:
        sort_key = "period"
    sort_dir = request.GET.get("dir", "desc" if request.GET.get("mode") == "past" else "asc")
    if sort_dir not in {"asc", "desc"}:
        sort_dir = "asc"
    bookings = Booking.objects.select_related("group_profile").order_by("start_date", "id")
    mode = request.GET.get("mode", "current")
    today = timezone.localdate()
    if mode == "past":
        bookings = bookings.filter(end_date__lt=today)
    elif mode == "all":
        pass
    else:
        mode = "current"
        bookings = bookings.filter(end_date__gte=today)
    year = (request.GET.get("year") or "").strip()
    month = (request.GET.get("month") or "").strip()
    try:
        if year:
            bookings = bookings.filter(start_date__year=int(year))
        if month:
            bookings = bookings.filter(start_date__month=int(month))
    except ValueError:
        pass
    field_map = {"period": "start_date", "name": "custom_name", "guests": "guest_count", "arrival": "arrival_meal", "departure": "departure_meal"}
    if sort_key == "period" and sort_dir == "desc":
        bookings = bookings.order_by("-end_date", "id")
    elif sort_key != "period":
        bookings = bookings.order_by(("-" if sort_dir == "desc" else "") + field_map[sort_key], "id")
    bookings = list(bookings)
    if sort_key == "name":
        bookings.sort(key=lambda booking: ((booking.group_profile.name if booking.group_profile else booking.custom_name).lower()), reverse=(sort_dir == "desc"))
    from .services import booking_work_hours_for_many
    work_hours = booking_work_hours_for_many(bookings) if request.user.is_staff else {}
    for booking in bookings:
        booking.work_hours = work_hours.get(booking.pk)
    return render(request, "bookings/booking_list.html", {
        "bookings": bookings,
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "mode": mode,
        "year": year,
        "month": month,
        "today": today,
        "month_choices": [(idx, name) for idx, name in enumerate(GERMAN_MONTHS[1:], start=1)],
        "has_active_filters": bool(mode != "current" or year or month),
    })


@staff_required
def booking_month_import(request):
    groups = list(GroupProfile.objects.order_by("name"))
    default_year = timezone.localdate().year
    prompt = f'''Extrahiere alle Freizeiten und Gruppen des gesamten Dokuments/Monats. Antworte ausschließlich mit einem JSON-Array [ {{...}}, {{...}} ].

Regeln:
1. Aufeinanderfolgende Tage derselben Gruppe zu EINER Buchung (start_date bis end_date) zusammenfassen; Gästezahl typisch/maximal für die Gruppe.
2. Wechseltage und parallele Gruppen als separate Objekte ausgeben, niemals Kombi-Namen erfinden.
3. Tage ohne Gäste (0 Gäste/Ruhetag) weglassen.
4. Bekannte Gruppen exakt verwenden, wenn Name oder Alias passt.
5. Je Objekt exakt dieses Schema: group_name (String, Pflicht), custom_name (String, optional), start_date (YYYY-MM-DD), end_date (YYYY-MM-DD, >= start_date), guest_count (Ganzzahl >= 0), arrival_meal ("FR"=Frühstück, "ME"=Mittagessen, "K&K"=Kaffee & Kuchen, "AE"=Abendessen oder null), departure_meal ("FR", "ME", "FS"=Später Nachmittag, "K&K", "AE"=Abendessen oder null), info_text (String, optional, max. 255 Zeichen), use_historical_recommendation (optional Boolean, Standard true; false bei Ausnahmeterminen ohne historische Personalwerte).
Wichtig bei K&K: "mit K&K" während des Aufenthalts ist KEINE Anreise zum K&K – arrival_meal nur auf "K&K" setzen, wenn ausdrücklich "zum K&K" / "ab K&K" (Anreise nachmittags) gemeint ist.
Falls im Text kein Jahr steht, verwende das aktuelle/naheliegende Jahr ({default_year}). Besonderheiten wie Zimmerrunde, TA oder Uhrzeiten gehören in info_text.

Beispiel:
[{{"group_name":"Jugendcamp Nord","start_date":"{default_year}-07-01","end_date":"{default_year}-07-05","guest_count":30,"arrival_meal":"AE","departure_meal":"ME","info_text":"Anreise am Nachmittag"}},{{"group_name":"Musikwochenende","start_date":"{default_year}-07-05","end_date":"{default_year}-07-08","guest_count":20,"arrival_meal":null,"departure_meal":null,"info_text":""}}]

Bekannte Gruppen (Name und Aliase):
''' + "\n".join(f"- {g.name}: {', '.join(map(str, g.aliases or []))}" for g in groups)
    error = ""
    rows = []
    if request.method == "POST":
        raw = request.POST.get("json_text", "")
        if request.POST.get("action") == "import":
            selected = request.POST.getlist("selected")
            use_history = set(request.POST.getlist("use_historical_recommendation"))
            history_flags_present = "history_flags_present" in request.POST
            stored = request.session.get("booking_month_import_rows", [])
            chosen = [(idx, row) for idx, row in enumerate(stored) if str(idx) in selected]
            try:
                with transaction.atomic():
                    for idx, row in chosen:
                        group = next((g for g in groups if row["group_name"].casefold() in [g.name.casefold(), *(str(a).casefold() for a in (g.aliases or []))]), None)
                        if group is None:
                            group = GroupProfile.objects.create(name=row["group_name"])
                            groups.append(group)
                        Booking.objects.create(group_profile=group, custom_name=row["custom_name"] or group.name,
                            start_date=datetime.date.fromisoformat(row["start_date"]), end_date=datetime.date.fromisoformat(row["end_date"]),
                            guest_count=row["guest_count"], arrival_meal=row["arrival_meal"], departure_meal=row["departure_meal"], info_text=row["info_text"],
                            use_historical_recommendation=(str(idx) in use_history if history_flags_present else row["use_historical_recommendation"]))
            except (IntegrityError, ValueError):
                messages.error(request, "Import fehlgeschlagen; bitte Vorschau erneut prüfen.")
                return redirect("booking_month_import")
            request.session.pop("booking_month_import_rows", None)
            messages.success(request, f"{len(chosen)} Buchungen importiert.")
            return redirect("booking_list")
        try:
            start, end = raw.find("["), raw.rfind("]")
            if start < 0 or end < start:
                raise ValueError("Kein JSON-Array gefunden.")
            parsed = json.loads(raw[start:end + 1])
            if not isinstance(parsed, list):
                raise ValueError("Erwartet wird ein JSON-Array.")
            if not parsed:
                raise ValueError("Das JSON-Array enthält keine Buchungen.")
            for idx, item in enumerate(parsed, 1):
                if not isinstance(item, dict):
                    raise ValueError(f"Eintrag {idx}: erwartet wird ein Objekt.")
                recommendation = item.get("use_historical_recommendation", True)
                if not isinstance(recommendation, bool):
                    raise ValueError(f"Eintrag {idx}: Empfehlungseinstellung ist ungültig.")
                row = {"group_name": str(item.get("group_name", "")).strip(), "custom_name": str(item.get("custom_name", "")).strip(),
                       "start_date": item.get("start_date"), "end_date": item.get("end_date"), "guest_count": item.get("guest_count"),
                       "arrival_meal": item.get("arrival_meal"), "departure_meal": item.get("departure_meal"), "info_text": str(item.get("info_text", "")),
                       "use_historical_recommendation": recommendation}
                try:
                    sd, ed = datetime.date.fromisoformat(row["start_date"]), datetime.date.fromisoformat(row["end_date"])
                    guests = row["guest_count"]
                    if sd.isoformat() != row["start_date"] or ed.isoformat() != row["end_date"] or ed < sd or isinstance(guests, bool) or not isinstance(guests, int) or guests < 0:
                        raise ValueError
                    if not row["group_name"] or len(row["group_name"]) > 100 or len(row["custom_name"]) > 150 or len(row["info_text"]) > 255:
                        raise ValueError
                    if row["arrival_meal"] not in (None, "FR", "ME", "K&K", "AE") or row["departure_meal"] not in (None, "FR", "ME", "K&K", "AE"):
                        raise ValueError
                except (ValueError, TypeError):
                    raise ValueError(f"Eintrag {idx}: Datum, Gästezahl, Gruppenname, Länge oder Mahlzeit ist ungültig.")
                row["duplicate"] = Booking.objects.filter(start_date=sd, end_date=ed).filter(
                    models.Q(custom_name__iexact=row["group_name"]) | models.Q(group_profile__name__iexact=row["group_name"]) | models.Q(group_profile__aliases__icontains=row["group_name"])
                ).exists()
                matches = next((g for g in groups if row["group_name"].casefold() in [g.name.casefold(), *(str(a).casefold() for a in (g.aliases or []))]), None)
                row["existing_group"] = bool(matches)
                rows.append(row)
            rows.sort(key=lambda row: row["start_date"])
            request.session["booking_month_import_rows"] = [{k: v for k, v in row.items() if k not in {"duplicate", "existing_group"}} for row in rows]
        except (ValueError, json.JSONDecodeError) as exc:
            error = f"JSON konnte nicht geprüft werden: {exc}"
            rows = []
    return render(request, "bookings/booking_month_import.html", {"prompt": prompt, "rows": rows, "error": error, "json_text": request.POST.get("json_text", "")})


@staff_required
def booking_history_review(request, pk):
    booking = get_object_or_404(Booking, pk=pk, end_date__lt=timezone.localdate())
    from apps.roster.models import DailyShiftAssignment
    from .services import booking_work_hours

    shifts = DailyShiftAssignment.objects.filter(date__range=(booking.start_date, booking.end_date))
    k_count = max((int(shift.slot1 == "K") + int(shift.slot2 == "K") for shift in shifts), default=0)
    s_count = max((int(shift.slot1 == "S") + int(shift.slot2 == "S") for shift in shifts), default=0)
    h_count = max((sum(code in {"H", "HR", "HL"} for code in (shift.slot1, shift.slot2)) for shift in shifts), default=0)
    hours = booking_work_hours(booking)
    initial = {
        "group_name": booking.group_profile.name if booking.group_profile else booking.custom_name,
        "year": booking.end_date.year, "guest_count": booking.guest_count,
        "k_count": k_count, "s_count": s_count, "h_count": h_count,
        "arrival_meal": booking.arrival_meal or "", "departure_meal": booking.departure_meal or "",
        "stay_notes": (f"Gäste-Arbeitszeit: {hours['total']:.1f} h (Küche {hours['küche']:.1f} h, "
                       f"Frühdienst {hours['frühdienst']:.1f} h, Spüler {hours['spüler']:.1f} h, "
                       f"Haus {hours['haus']:.1f} h; {hours['hours_per_guest']:.2f} h/Gast)"),
    }
    form = BookingHistoryForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        group, _ = GroupProfile.objects.get_or_create(name=form.cleaned_data["group_name"].strip())
        stay = form.save(commit=False)
        stay.group = group
        stay.save()
        booking.group_profile = group
        booking.is_reviewed_to_history = True
        booking.save(update_fields=["group_profile", "is_reviewed_to_history"])
        messages.success(request, "Aufenthalt wurde ins Gruppenwissen übernommen.")
        return redirect("booking_list")
    return render(request, "bookings/booking_history_review.html", {"booking": booking, "form": form})


@staff_required
def booking_year_plan(request):
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        if not 1 <= year <= 9998:
            raise ValueError
    except (TypeError, ValueError):
        year = today.year
    months = [
        {"number": month, "name": name, "days": []}
        for month, name in enumerate(("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"), 1)
    ]
    days_in_year = (datetime.date(year + 1, 1, 1) - datetime.date(year, 1, 1)).days
    bookings = list(Booking.objects.filter(start_date__lte=datetime.date(year, 12, 31), end_date__gte=datetime.date(year, 1, 1)).select_related("group_profile").order_by("start_date", "id"))
    palette = ("sky", "emerald", "amber", "violet", "rose", "teal", "orange", "indigo")
    booking_colors = {booking.pk: palette[index % len(palette)] for index, booking in enumerate(bookings)}
    by_date = {}
    for booking in bookings:
        start = max(booking.start_date, datetime.date(year, 1, 1))
        end = min(booking.end_date, datetime.date(year, 12, 31))
        while start <= end:
            by_date.setdefault(start, []).append(booking)
            start += datetime.timedelta(days=1)
    overlaps = {day for day, entries in by_date.items() if len(entries) >= 2}
    for booking in bookings:
        booking.year_plan_color = booking_colors[booking.pk]
    for entries in by_date.values():
        entries.sort(key=lambda booking: (booking.start_date, booking.pk))
    occupied_days = len(by_date)
    rows = []
    for day in range(1, 32):
        cells = []
        for month in months:
            try:
                current = datetime.date(year, month["number"], day)
            except ValueError:
                cells.append({"day": day, "valid": False})
                continue
            day_bookings = by_date.get(current, [])
            guests = sum(booking.guest_count for booking in day_bookings)
            cells.append({"day": day, "valid": True, "date": current, "weekday": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")[current.weekday()], "weekend": current.weekday() >= 5, "bookings": day_bookings, "guests": guests, "overlap": current in overlaps, "today": current == today, "starts_booking": any(booking.start_date == current for booking in day_bookings), "ends_booking": any(booking.end_date == current for booking in day_bookings)})
        rows.append({"day": day, "cells": cells})
    return render(request, "bookings/booking_year_plan.html", {"year": year, "months": months, "rows": rows, "booking_count": len(bookings), "occupied_days": occupied_days, "occupancy": round(occupied_days * 100 / days_in_year, 1), "previous_year": year - 1, "next_year": year + 1})


@staff_required
def booking_create(request):
    drawer_mode = is_drawer_request(request)
    initial = {}
    try:
        initial["start_date"] = datetime.date.fromisoformat(request.GET.get("start_date", ""))
    except (ValueError, TypeError):
        pass
    form = BookingForm(request.POST or None, initial=initial)
    links_formset = BookingLinkFormSet(request.POST or None, prefix="links")
    if request.method == "POST" and form.is_valid() and links_formset.is_valid():
        booking = form.save()
        links_formset.instance = booking
        links_formset.save()
        messages.success(request, "Buchung wurde angelegt.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("booking_list"))
        return redirect("booking_list")
    template = "bookings/_booking_form_drawer.html" if drawer_mode else "bookings/booking_form.html"
    return render(request, template, {"form": form, "links_formset": links_formset, "is_create": True, "drawer_mode": drawer_mode})


@staff_required
def booking_edit(request, pk):
    drawer_mode = is_drawer_request(request)
    booking = get_object_or_404(Booking, pk=pk)
    form = BookingForm(request.POST or None, instance=booking)
    links_formset = BookingLinkFormSet(request.POST or None, instance=booking, prefix="links")
    if request.method == "POST" and form.is_valid() and links_formset.is_valid():
        form.save()
        links_formset.save()
        messages.success(request, "Buchung wurde gespeichert.")
        if drawer_mode:
            return drawer_redirect_response(request, reverse("booking_list"))
        return redirect("booking_list")
    template = "bookings/_booking_form_drawer.html" if drawer_mode else "bookings/booking_form.html"
    return render(request, template, {"form": form, "links_formset": links_formset, "booking": booking, "is_create": False, "drawer_mode": drawer_mode})


@staff_required
@require_POST
def booking_delete(request, pk):
    get_object_or_404(Booking, pk=pk).delete()
    messages.success(request, "Buchung wurde gelöscht.")
    return redirect("booking_list")


@staff_required
def group_list(request):
    search_query = (request.GET.get("q") or "").strip()
    groups = GroupProfile.objects.prefetch_related("stays").order_by("name")
    if search_query:
        needle = search_query.lower()
        groups = [
            group for group in groups
            if needle in group.name.lower() or any(needle in str(alias).lower() for alias in (group.aliases or []))
        ]
    return render(request, "bookings/group_list.html", {
        "groups": groups,
        "search_query": search_query,
        "has_active_filters": bool(search_query),
    })


@staff_required
def group_detail(request, pk=None):
    group = get_object_or_404(GroupProfile.objects.prefetch_related("stays"), pk=pk) if pk else None
    form = GroupProfileForm(request.POST or None, instance=group)
    stay_form = PastStayForm(instance=None, prefix="stay")
    if request.method == "POST" and "save_group" in request.POST and form.is_valid():
        group = form.save()
        messages.success(request, "Gruppenprofil wurde gespeichert.")
        return redirect("group_detail", pk=group.pk)
    return render(request, "bookings/group_detail.html", {"group": group, "form": form, "stay_form": stay_form})


@staff_required
@require_POST
def paststay_create(request, group_pk):
    group = get_object_or_404(GroupProfile, pk=group_pk)
    form = PastStayForm(request.POST, prefix="stay")
    if form.is_valid():
        stay = form.save(commit=False)
        stay.group = group
        stay.save()
        messages.success(request, "Historischer Aufenthalt wurde angelegt.")
    else:
        messages.error(request, "Bitte prüfe die Angaben zum historischen Aufenthalt.")
    return redirect("group_detail", pk=group.pk)


@staff_required
@require_POST
def paststay_edit(request, group_pk, pk):
    group = get_object_or_404(GroupProfile, pk=group_pk)
    stay = get_object_or_404(PastStay, pk=pk, group=group)
    form = PastStayForm(request.POST, instance=stay, prefix="stay")
    if form.is_valid():
        form.save()
        messages.success(request, "Historischer Aufenthalt wurde gespeichert.")
    else:
        messages.error(request, "Bitte prüfe die Angaben.")
    return redirect("group_detail", pk=group.pk)


@staff_required
@require_POST
def paststay_delete(request, group_pk, pk):
    group = get_object_or_404(GroupProfile, pk=group_pk)
    get_object_or_404(PastStay, pk=pk, group=group).delete()
    messages.success(request, "Historischer Aufenthalt wurde gelöscht.")
    return redirect("group_detail", pk=group.pk)
