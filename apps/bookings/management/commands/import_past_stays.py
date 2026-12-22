import datetime
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.bookings.models import GroupProfile, PastStay

VALID_ARRIVAL = {"FR", "ME", "K&K", "AE"}
VALID_DEPARTURE = {"FR", "ME", "K&K", "AE"}


class Command(BaseCommand):
    help = "Importiert extrahierte historische Aufenthalte aus einer JSON-Datei in GroupProfile & PastStay."

    def add_arguments(self, parser):
        parser.add_argument("json_file", type=str, help="Pfad zu einer JSON-Datei mit gruppierten Aufenthalten.")

    @transaction.atomic
    def handle(self, *args, **options):
        pfad = Path(options["json_file"])
        if not pfad.exists():
            raise CommandError(f"Datei nicht gefunden: {pfad}")

        with open(pfad, "r", encoding="utf-8") as f:
            data = json.load(f)

        today = timezone.localdate()
        groups_created = 0
        stays_created = 0
        stays_skipped = 0

        for group_name, payload in data.items():
            group, g_new = GroupProfile.objects.get_or_create(name=group_name)
            if g_new:
                groups_created += 1

            # Aliase sauber zusammenführen (ohne bestehende zu löschen)
            existing_aliases = set(group.aliases or [])
            new_aliases = set(payload.get("aliases") or [])
            merged_aliases = sorted(existing_aliases | new_aliases)
            if merged_aliases != (group.aliases or []):
                group.aliases = merged_aliases
                group.save(update_fields=["aliases"])

            for stay in payload.get("stays", []):
                year = int(stay.get("year", 0))
                guest_count = int(stay.get("guest_count", 0))
                k_count = int(stay.get("k_count", 0))
                s_count = int(stay.get("s_count", 1))
                h_count = stay.get("h_count")
                h_count = int(h_count) if h_count is not None else None

                # Enddatum prüfen: Keine reinen Zukunfts-Buchungen ohne echte Vergangenheit importieren
                end_str = stay.get("end_date")
                is_future = False
                if end_str:
                    try:
                        is_future = datetime.date.fromisoformat(end_str) >= today
                    except ValueError:
                        pass

                # Schutzfilter gegen leere Zukunfts-Vorlagen (wie 2027 mit k_count=0)
                if year >= 2027 or is_future or guest_count <= 0 or (guest_count >= 30 and k_count == 0):
                    stays_skipped += 1
                    continue

                arrival = stay.get("arrival_meal", "")
                if arrival not in VALID_ARRIVAL:
                    arrival = ""

                departure = stay.get("departure_meal", "")
                if departure not in VALID_DEPARTURE:
                    departure = ""

                notes = str(stay.get("stay_notes", "") or "").strip()[:255]

                _, s_new = PastStay.objects.get_or_create(
                    group=group,
                    year=year,
                    guest_count=guest_count,
                    k_count=k_count,
                    s_count=s_count,
                    defaults={
                        "h_count": h_count,
                        "arrival_meal": arrival,
                        "departure_meal": departure,
                        "stay_notes": notes,
                    },
                )
                if s_new:
                    stays_created += 1
                else:
                    PastStay.objects.filter(
                        group=group, year=year, guest_count=guest_count,
                        k_count=k_count, s_count=s_count,
                    ).update(h_count=h_count)

        self.stdout.write(
            self.style.SUCCESS(
                f"Import fertig: {groups_created} neue Gruppen, "
                f"{stays_created} neue Aufenthalte gespeichert, "
                f"{stays_skipped} leere/zukünftige Einträge übersprungen."
            )
        )