from django.db import models

class GroupProfile(models.Model):
    """Die Stamm-Akte der Gruppe."""
    name = models.CharField("Name der Gruppe", max_length=100, unique=True)
    aliases = models.JSONField("Namensvarianten", default=list)  # Beispiel: ["Jugendgruppe Nord", "Jugendgruppe"]
    general_notes = models.TextField("Allgemeine Besonderheiten (dauerhaft)", blank=True)

    def __str__(self):
        return self.name

    def get_meal_recommendation_for_guests(self, target_guests: int) -> dict:
        """Liefert historische Mahlzeiten auch dann, wenn der Gäste-Match zu ungenau ist."""
        stays = list(self.stays.all())
        if not stays:
            return None
        stay = min(stays, key=lambda item: abs(item.guest_count - target_guests))
        return {"arrival_meal": stay.arrival_meal, "departure_meal": stay.departure_meal}

    def get_recommendation_for_guests(self, target_guests: int) -> dict:
        """
        Findet den historischen Aufenthalt, der der Ziel-Gästezahl am nächsten liegt,
        und gibt dessen erprobte Personalwerte zurück!
        """
        past_stays = self.stays.all()

        # Fallback: Wenn wir die Gruppe noch nie im Haus hatten -> Standard-Formel
        if not past_stays.exists():
            return None

        # Finde den Aufenthalt mit der geringsten Differenz zur aktuellen Gästezahl
        best_match = min(past_stays, key=lambda stay: abs(stay.guest_count - target_guests))
        difference = abs(best_match.guest_count - target_guests)
        if difference > 20 and difference / max(target_guests, 1) > 0.30:
            return None

        return {
            "matched_stay_year": best_match.year,
            "matched_guests": best_match.guest_count,
            "recommended_k": best_match.k_count,
            "recommended_s": best_match.s_count,
            "recommended_h": best_match.h_count,
            "arrival_meal": best_match.arrival_meal,
            "departure_meal": best_match.departure_meal,
            "notes": best_match.stay_notes
        }


class PastStay(models.Model):
    """Ein konkreter, vergangener Aufenthalt dieser Gruppe."""
    group = models.ForeignKey(GroupProfile, on_delete=models.CASCADE, related_name="stays")
    year = models.PositiveIntegerField("Jahr", default=2024)
    guest_count = models.PositiveIntegerField("Tatsächliche Gästeanzahl")

    # Was hat damals wirklich funktioniert?
    k_count = models.PositiveIntegerField("Eingesetzte Köche (K)")
    s_count = models.PositiveIntegerField("Eingesetzte Spüler (S)")
    h_count = models.PositiveIntegerField("Eingesetzte Hausputz-Kräfte (H)", null=True, blank=True)

    arrival_meal = models.CharField("Anreise zu", max_length=10, blank=True,
                                    choices=[("FR", "Frühstück"), ("ME", "Mittagessen"), ("K&K", "Kaffee & Kuchen"),
                                             ("AE", "Abendessen")])
    departure_meal = models.CharField("Abreise nach", max_length=10, blank=True,
                                      choices=[("FR", "Frühstück"), ("ME", "Mittagessen"), ("K&K", "Kaffee & Kuchen"),
                                               ("AE", "Abendessen")])
    stay_notes = models.CharField("Notizen zu diesem Aufenthalt", max_length=255, blank=True)

    class Meta:
        ordering = ["-year", "guest_count"]

    def __str__(self):
        return f"{self.group.name} ({self.year}): {self.guest_count} Gäste -> {self.k_count}K, {self.s_count}S"

class Booking(models.Model):
    """Konkreter Aufenthalt im Kalender."""
    group_profile = models.ForeignKey(GroupProfile, on_delete=models.SET_NULL, null=True, blank=True)
    custom_name = models.CharField("Veranstaltung / Name", max_length=150)
    start_date = models.DateField("Anreisedatum")
    end_date = models.DateField("Abreisedatum")
    guest_count = models.PositiveIntegerField("Anzahl Gäste")

    arrival_meal = models.CharField("Anreise zum", max_length=10, blank=True, null=True,
                                    choices=[("FR", "Frühstück"), ("ME", "Mittagessen"), ("K&K", "Kaffee & Kuchen"),
                                             ("AE", "Abendessen")])
    departure_meal = models.CharField("Abreise nach", max_length=10, blank=True, null=True,
                                      choices=[("FR", "Frühstück"), ("ME", "Mittagessen"), ("K&K", "Kaffee & Kuchen"),
                                               ("AE", "Abendessen")])
    info_text = models.CharField("Infos (z.B. Zimmerrunde)", max_length=255, blank=True)
    is_reviewed_to_history = models.BooleanField("Ins Gruppenwissen übernommen", default=False)
    use_historical_recommendation = models.BooleanField("Historische Gruppen-Empfehlung im Dienstplan nutzen", default=True)

    def __str__(self):
        return f"{self.custom_name} ({self.start_date} bis {self.end_date})"


class BookingLink(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="links")
    title = models.CharField("Titel", max_length=100)
    url = models.URLField("URL", max_length=500)

    def clean(self):
        from django.core.exceptions import ValidationError
        from urllib.parse import urlsplit

        if urlsplit(self.url).scheme.lower() not in {"http", "https"}:
            raise ValidationError({"url": "Die URL muss mit http:// oder https:// beginnen."})

    def __str__(self):
        return self.title
