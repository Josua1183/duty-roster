import datetime
from datetime import timedelta
from typing import Dict, List, Optional, Tuple

from apps.common.models import DEFAULT_HOUSEKEEPING_THRESHOLDS, DEFAULT_KITCHEN_THRESHOLDS
from apps.bookings.models import Booking
from .solver_constants import TASKS_SET

# -------------------------------------------------------------
# Hilfsfunktionen für Bedarfsermittlung
# -------------------------------------------------------------
def _validated_thresholds(thresholds, fallback):
    if not isinstance(thresholds, (list, tuple)) or not thresholds:
        thresholds = fallback
    parsed = []
    try:
        for item in thresholds:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError
            guest_count, workers = item
            if (
                type(guest_count) is not int or guest_count < 0
                or type(workers) is not int or workers < 0
            ):
                raise ValueError
            parsed.append((guest_count, workers))
    except (TypeError, ValueError):
        parsed = list(fallback)
    parsed.sort()
    if (
        len({guest_count for guest_count, _ in parsed}) != len(parsed)
        or any(parsed[index][1] > parsed[index + 1][1] for index in range(len(parsed) - 1))
    ):
        parsed = list(fallback)
    return parsed


def _threshold_count(gaeste: int, thresholds, fallback) -> int:
    matching = [workers for guests, workers in _validated_thresholds(thresholds, fallback) if gaeste >= guests]
    return matching[-1] if matching else 0


def berechne_kuechenhelfer(gaeste: int, thresholds=None) -> int:
    return _threshold_count(gaeste, thresholds or DEFAULT_KITCHEN_THRESHOLDS, DEFAULT_KITCHEN_THRESHOLDS)


def berechne_hausputz(gaeste: int, thresholds=None) -> int:
    return _threshold_count(gaeste, thresholds or DEFAULT_HOUSEKEEPING_THRESHOLDS, DEFAULT_HOUSEKEEPING_THRESHOLDS)


def _setting(settings_object, field, default):
    return getattr(settings_object, field, default) if settings_object is not None else default


def _normalize_task_for_model(slot_val: Optional[str]) -> str:
    """Wandelt UI/DB-Werte wie 'F' oder None sicher in einen gültigen TASKS-Wert um."""
    if not slot_val or slot_val in ("F", "-"):
        return "-"
    if slot_val in TASKS_SET:
        return slot_val
    return "-"


def _meal(b: Booking, field: str) -> Optional[str]:
    value = getattr(b, field, None)
    if value:
        return value
    group = getattr(b, "group_profile", None)
    recommendation = group.get_meal_recommendation_for_guests(b.guest_count) if group and getattr(b, "use_historical_recommendation", True) else None
    return recommendation.get(field) if recommendation else None


def bestimme_fruehdienst_typ(
    d: datetime.date,
    bookings: List[Booking],
) -> Optional[str]:
    """
    Bestimmt den Frühdienst-Typ für ein Datum d:
    - FD_ganztag: Gästefrühstück heute UND morgen (FD in beiden Slots nötig)
    - FD_anreise:  Kein Frühstück heute, aber morgen (FD nur Slot 2 / Vorbereitung nachmittags)
    - FD_abreise:  Frühstück heute, aber morgen keines (FD nur Slot 1 / Frühstücksservice vormittags)
    - None:        Weder heute noch morgen Frühstück
    """
    morgen = d + timedelta(days=1)

    heute_bookings = [b for b in bookings if b.start_date <= d <= b.end_date and b.guest_count > 0]
    morgen_bookings = [b for b in bookings if b.start_date <= morgen <= b.end_date and b.guest_count > 0]

    heute_fruehstueck = any(
        (b.start_date < d) or (b.start_date == d and _meal(b, "arrival_meal") == "FR")
        for b in heute_bookings
    )

    uebernachten_heute_auf_morgen = any(
        (b.start_date <= d and b.end_date >= morgen)
        for b in heute_bookings
    )
    anreise_morgen_fruehstueck = any(
        (b.start_date == morgen and _meal(b, "arrival_meal") == "FR")
        for b in morgen_bookings
    )
    morgen_fruehstueck = uebernachten_heute_auf_morgen or anreise_morgen_fruehstueck

    if heute_fruehstueck and morgen_fruehstueck:
        return "FD_ganztag"
    elif not heute_fruehstueck and morgen_fruehstueck:
        return "FD_anreise"
    elif heute_fruehstueck and not morgen_fruehstueck:
        return "FD_abreise"
    return None


def ermittle_tages_bedarfe(
    current_dates: List[datetime.date],
    bookings: List[Booking],
    settings_object=None,
) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """
    Ermittelt den täglichen Schichtbedarf für alle Tage im Monat.
    Unterstützt mehrere parallele Buchungen und Zwischenwechsel an einem Tag.
    """
    tages_bedarfe: Dict[str, dict] = {}
    day_info: Dict[str, dict] = {}
    kitchen_thresholds = _setting(settings_object, "kitchen_thresholds", DEFAULT_KITCHEN_THRESHOLDS)
    housekeeping_thresholds = _setting(settings_object, "housekeeping_thresholds", DEFAULT_HOUSEKEEPING_THRESHOLDS)
    double_service_threshold = _setting(settings_object, "double_service_guest_threshold", 150)
    if type(double_service_threshold) is not int or double_service_threshold < 0:
        double_service_threshold = 150
    office_enabled = _setting(settings_object, "office_enabled", True)
    office_weekday = _setting(settings_object, "office_weekday", 1)
    laundry_enabled = _setting(settings_object, "laundry_enabled", True)
    laundry_weekday = _setting(settings_object, "laundry_weekday", 1)
    house_round_enabled = _setting(settings_object, "house_round_enabled", True)
    staff_breakfast_enabled = _setting(settings_object, "staff_breakfast_enabled", True)
    office_weekday = office_weekday if type(office_weekday) is int and office_weekday in range(7) else 1
    laundry_weekday = laundry_weekday if type(laundry_weekday) is int and laundry_weekday in range(7) else 1

    tage_ohne_spueler = 0
    for k in [1, 2]:
        check_tag = current_dates[0] - timedelta(days=k)
        hatte_gaeste = any(b.start_date <= check_tag <= b.end_date and b.guest_count > 0 for b in bookings)
        if not hatte_gaeste:
            tage_ohne_spueler += 1
        else:
            break

    for d in current_dates:
        d_str = d.strftime("%Y-%m-%d")

        active_bookings = [b for b in bookings if b.start_date <= d <= b.end_date and b.guest_count > 0]
        gaeste = sum(b.guest_count for b in active_bookings)
        hat_gaeste = gaeste > 0

        departing_bookings = [b for b in active_bookings if b.end_date == d]
        arriving_bookings = [b for b in active_bookings if b.start_date == d]
        staying_overnight = any(b.end_date > d for b in active_bookings)

        ist_abreisetag = len(departing_bookings) > 0
        ist_anreisetag = len(arriving_bookings) > 0
        ist_zwischen_wechsel = ist_abreisetag and (ist_anreisetag or staying_overnight)

        departure_meals = [_meal(b, "departure_meal") for b in departing_bookings]
        arrival_meals = [_meal(b, "arrival_meal") for b in arriving_bookings]
        keine_gaeste_heute_abend = (
            ist_abreisetag and not staying_overnight and not ist_anreisetag
            and all(meal in ["FR", "ME"] for meal in departure_meals)
        )
        abreise_nach_ae = (
            ist_abreisetag and not staying_overnight
            and all(meal == "AE" for meal in departure_meals)
        )
        reine_fr_abreise = (
            ist_abreisetag and not staying_overnight and not ist_anreisetag
            and all(meal == "FR" for meal in departure_meals)
        )
        anreise_abend = (
            ist_anreisetag and not ist_abreisetag
            and not any(b.start_date < d for b in active_bookings)
            and all(meal in ["AE", "K&K"] for meal in arrival_meals)
        )

        abreise_meal = departure_meals[0] if departure_meals else None
        anreise_meal = arrival_meals[0] if arrival_meals else None
        recommendations = [
            recommendation for b in active_bookings
            if getattr(b, "group_profile", None)
            and getattr(b, "use_historical_recommendation", True)
            and (recommendation := b.group_profile.get_recommendation_for_guests(b.guest_count))
        ]

        gestern = d - timedelta(days=1)
        gestern_bookings = [b for b in bookings if b.start_date <= gestern <= b.end_date and b.guest_count > 0]
        gestern_abreise = any(b.end_date == gestern for b in gestern_bookings)
        gestern_gaeste = sum(b.guest_count for b in gestern_bookings)
        gestern_abreise_nach_ae = gestern_abreise and all(
            getattr(b, "departure_meal", None) == "AE"
            for b in gestern_bookings if b.end_date == gestern
        )
        gestern_neue_uebernachtung = any(
            b.start_date == gestern and b.end_date > gestern and b.guest_count > 0 for b in bookings
        )
        gestern_ae_putz_noetig = gestern_abreise_nach_ae and not gestern_neue_uebernachtung and not ist_abreisetag
        fruehe_abreise_heute = any(meal in ["FR", "ME", "K&K"] for meal in departure_meals)
        abreise_nach_ae = ist_abreisetag and not staying_overnight and all(meal == "AE" for meal in departure_meals)

        dienste: dict = {}
        info: dict = {
            "anreise": anreise_meal,
            "abreise": abreise_meal,
            "zwischen_wechsel": ist_zwischen_wechsel,
            "gaeste": gaeste,
            "kl_halb": keine_gaeste_heute_abend and not reine_fr_abreise,
            "reine_fr_abreise": reine_fr_abreise,
            "k_vormittag_only": ist_abreisetag and not staying_overnight and not ist_anreisetag and all(meal == "ME" for meal in departure_meals),
            "s_vormittag_only": reine_fr_abreise or keine_gaeste_heute_abend,
            "s_abend_only": anreise_abend,
            "hat_gaeste_abends": hat_gaeste and not keine_gaeste_heute_abend and not reine_fr_abreise,
        }

        # 1. Frühdienst (FD)
        fd_typ = bestimme_fruehdienst_typ(d, bookings)
        if fd_typ is not None:
            dienste[fd_typ] = 2 if gaeste >= double_service_threshold else 1

        # 2. Mitarbeiterfrühstück (M)
        heute_hat_gaeste_fruehstueck = fd_typ in ["FD_ganztag", "FD_abreise"]
        if staff_breakfast_enabled and not heute_hat_gaeste_fruehstueck:
            dienste["M"] = 1

        # 3. Küchenleitung (KL) & Küche (K)
        s_count = 1
        if hat_gaeste:
            standard_k_bedarf = berechne_kuechenhelfer(gaeste, kitchen_thresholds)
            if recommendations:
                k_bedarf = max(
                    standard_k_bedarf,
                    max(recommendation.get("recommended_k") or 0 for recommendation in recommendations),
                )
                s_count = max(recommendation.get("recommended_s") or 1 for recommendation in recommendations)
            else:
                k_bedarf = standard_k_bedarf
                s_count = 1

            if len(active_bookings) > 1:
                k_bedarf = max(k_bedarf, standard_k_bedarf)
            if gaeste >= double_service_threshold:
                s_count = max(s_count, 2)
                if fd_typ is not None:
                    dienste[fd_typ] = 2

            if reine_fr_abreise:
                dienste["K_intern"] = 1
            else:
                if keine_gaeste_heute_abend:
                    dienste["KL/-"] = 1
                else:
                    dienste["KL"] = 1
                if k_bedarf > 0:
                    dienste["K"] = k_bedarf
        else:
            dienste["K_intern"] = 1

        # 4. Spüler (S)
        if hat_gaeste:
            if reine_fr_abreise:
                dienste["S_halb"] = 1
            elif anreise_abend:
                dienste["S_abend"] = s_count
            elif keine_gaeste_heute_abend:
                dienste["S_halb"] = 1
            else:
                dienste["S"] = s_count
            tage_ohne_spueler = 0
        else:
            tage_ohne_spueler += 1
            if tage_ohne_spueler >= 3:
                dienste["S_halb_flex"] = 1
                tage_ohne_spueler = 0

        # 5. Hausrunde (HR)
        if house_round_enabled and ((hat_gaeste and not ist_anreisetag and not ist_abreisetag) or (
            abreise_nach_ae and not fruehe_abreise_heute and not ist_anreisetag
        )):
            dienste["Hausrunde"] = 1

        # 6. Hausputz (H) & Hausputzleitung (HL)
        if (ist_abreisetag or ist_zwischen_wechsel) and (
            not abreise_nach_ae or any(
                (recommendation := b.group_profile.get_recommendation_for_guests(b.guest_count))
                and (recommendation.get("recommended_h") or 0) > 0
                for b in departing_bookings
                if getattr(b, "group_profile", None) and getattr(b, "use_historical_recommendation", True)
            )
        ):
            dienste["HL"] = 1
            abreise_gaeste = sum(b.guest_count for b in departing_bookings)
            standard_h_bedarf = berechne_hausputz(max(gaeste, abreise_gaeste), housekeeping_thresholds)
            h_recommendations = [
                b.group_profile.get_recommendation_for_guests(b.guest_count)
                for b in departing_bookings if getattr(b, "group_profile", None) and getattr(b, "use_historical_recommendation", True)
            ]
            dienste["H"] = max(
                standard_h_bedarf,
                max((r.get("recommended_h") or 0 for r in h_recommendations if r), default=0),
            )
        elif gestern_abreise and (not hat_gaeste or gestern_ae_putz_noetig):
            dienste["HL"] = 1
            yesterday_departures = [b for b in bookings if b.end_date == gestern and b.guest_count > 0]
            standard_h_bedarf = berechne_hausputz(gestern_gaeste, housekeeping_thresholds)
            h_recommendations = [
                b.group_profile.get_recommendation_for_guests(b.guest_count)
                for b in yesterday_departures if getattr(b, "group_profile", None) and getattr(b, "use_historical_recommendation", True)
            ]
            dienste["H"] = max(
                standard_h_bedarf,
                max((r.get("recommended_h") or 0 for r in h_recommendations if r), default=0),
            )

        # 7. Dienstag: Wäsche & Büro
        if office_enabled and d.weekday() == office_weekday:
            dienste["B_wochentag"] = 1
        if laundry_enabled and d.weekday() == laundry_weekday:
            dienste["W_Azubi"] = 1

        tages_bedarfe[d_str] = dienste
        day_info[d_str] = info

    return tages_bedarfe, day_info
