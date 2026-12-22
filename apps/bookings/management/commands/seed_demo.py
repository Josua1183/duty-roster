import os
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.bookings.models import Booking, GroupProfile, PastStay
from apps.users.models import CustomUser, EmployeeProfile


DEMO_EMPLOYEES = [
    ("Leitung", "leitung@example.org", "LEITUNG", ["K", "H", "B"]),
    ("Anna", "anna@example.org", "FSJ", ["K", "FD", "S", "H"]),
    ("Ben", "ben@example.org", "FSJ", ["K", "FD", "S", "H"]),
    ("Clara", "clara@example.org", "AZUBI", ["K", "FD", "S", "H", "W"]),
    ("David", "david@example.org", "AZUBI", ["K", "FD", "S", "H", "W"]),
    ("Eva", "eva@example.org", "CHEF", ["KL", "K", "H"]),
    ("Jonas", "jonas@example.org", "FEST", ["K", "FD", "H", "HR"]),
    ("Lena", "lena@example.org", "PART_TIME", ["K", "S", "W"]),
    ("Mia", "mia@example.org", "MINI", ["S", "H"]),
    ("Noah", "noah@example.org", "FERIE", ["K", "H", "W"]),
    ("Tom", "tom@example.org", "ORT", ["HR"]),
]

DEMO_GROUPS = [
    ("Jugendcamp Nord", 64, 4, 3, 5),
    ("Musikwochenende", 38, 2, 2, 3),
    ("Seminarwoche", 52, 4, 2, 4),
    ("Vereinsfreizeit", 86, 6, 4, 7),
]


class Command(BaseCommand):
    help = "Legt eine erfundene, wiederholt ausführbare Demo-Belegung an."

    @transaction.atomic
    def handle(self, *args, **options):
        demo_password = os.environ.get("SEED_DEMO_PASSWORD", "demo-only-change-me")
        employees_created = 0
        for name, email, role, skills in DEMO_EMPLOYEES:
            is_admin = role == "LEITUNG"
            user, user_created = CustomUser.objects.get_or_create(
                email=email,
                defaults={
                    "first_name": name,
                    "is_staff": is_admin,
                    "is_superuser": is_admin,
                },
            )
            if user_created:
                user.set_password(demo_password)
                user.save(update_fields=["password"])
            _, profile_created = EmployeeProfile.objects.get_or_create(
                user=user,
                defaults={"short_name": name, "role_type": role, "skills": skills},
            )
            employees_created += int(user_created or profile_created)

        today = timezone.localdate()
        next_monday = today + timedelta(days=7 - today.weekday())
        groups_created = 0
        bookings_created = 0
        past_stays_created = 0
        for index, (name, guests, kitchen, dish, cleaning) in enumerate(DEMO_GROUPS):
            group, group_created = GroupProfile.objects.get_or_create(name=name)
            groups_created += int(group_created)

            _, stay_created = PastStay.objects.get_or_create(
                group=group,
                year=today.year - 1,
                guest_count=guests,
                k_count=kitchen,
                s_count=dish,
                defaults={
                    "h_count": cleaning,
                    "arrival_meal": "ME",
                    "departure_meal": "AE",
                    "stay_notes": "Erfundener Demo-Aufenthalt",
                },
            )
            past_stays_created += int(stay_created)

            start_date = next_monday + timedelta(days=7 * index)
            _, booking_created = Booking.objects.update_or_create(
                custom_name=f"Demo: {name}",
                defaults={
                    "group_profile": group,
                    "start_date": start_date,
                    "end_date": start_date + timedelta(days=3),
                    "guest_count": guests,
                    "arrival_meal": "ME",
                    "departure_meal": "AE",
                    "info_text": "Beispielbuchung – frei erfundene Daten",
                },
            )
            bookings_created += int(booking_created)

        self.stdout.write(self.style.SUCCESS(
            f"Demo-Daten bereit: {employees_created} Teamprofile, {groups_created} Gruppen, "
            f"{past_stays_created} Beispielaufenthalte und {bookings_created} Buchungen neu angelegt."
        ))