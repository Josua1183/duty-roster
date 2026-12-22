import os
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.bookings.models import Booking, GroupProfile, PastStay
from apps.users.models import CustomUser, EmployeeProfile


DEMO_EMPLOYEES = [
    ("Leitung", "leitung@example.org", "LEITUNG", [], 0, False, False, 0, {}),
    ("Eva", "eva@example.org", "CHEF", ["KL", "K", "B", "P_gruen", "FD"], 32, False, False, 18, {"FD": 25}),
    ("Jonas", "jonas@example.org", "FEST", ["KL", "HL", "HR", "K", "H", "FD"], 40, False, False, 22, {}),
    ("Lena", "lena@example.org", "PART_TIME", ["K", "H"], 20, False, True, 22, {}),
    ("Anna", "anna@example.org", "FSJ", ["K", "H", "HR", "HL", "S", "FD", "P"], 40, True, False, 22, {}),
    ("Ben", "ben@example.org", "FSJ", ["K", "H", "HR", "S", "FD"], 40, True, False, 22, {}),
    ("Finn", "finn@example.org", "FSJ", ["K", "HR", "HL", "S", "FD", "P"], 40, True, False, 22, {}),
    ("Hannah", "hannah@example.org", "FSJ", ["K", "H", "HR", "HL", "S", "FD", "P"], 40, True, False, 22, {}),
    ("Max", "max@example.org", "FSJ", ["K", "H", "HR", "S", "FD", "P"], 40, True, False, 22, {}),
    ("Clara", "clara@example.org", "AZUBI", ["K", "H", "HR", "S", "FD", "W", "P_gruen"], 40, False, False, 22, {}),
    ("David", "david@example.org", "AZUBI", ["K", "H", "HR", "S", "FD", "W", "P_gruen"], 40, False, False, 22, {}),
    ("Mia", "mia@example.org", "MINI", ["KL", "K", "H", "HR", "HL", "S"], 8, False, False, 8, {}),
    ("Lukas", "lukas@example.org", "MINI", ["KL", "K", "H", "HR", "HL", "S"], 8, False, False, 8, {}),
    ("Sofie", "sofie@example.org", "MINI", ["KL", "K", "H", "HR", "HL", "S"], 6, False, False, 6, {}),
]

DEMO_GROUPS = [
    ("Jugendcamp Nord", 64, 2, 1, 3, "Zimmerrunde"),
    ("Musikwochenende", 38, 1, 1, 2, "mit K&K"),
    ("Vereinsfreizeit", 86, 2, 1, 4, "zum AE"),
    ("Seminarwoche", 52, 1, 1, 3, "nach ME"),
]

LEGACY_DEMO_EMAILS = ("noah@example.org", "tom@example.org")


class Command(BaseCommand):
    help = "Legt eine erfundene, wiederholt ausführbare Demo-Belegung an."

    @transaction.atomic
    def handle(self, *args, **options):
        demo_password = os.environ.get("SEED_DEMO_PASSWORD", "demo-only-change-me")
        employees_created = 0
        for name, email, role, skills, weekly_hours, can_m, only_half_day, max_days_month, preferences in DEMO_EMPLOYEES:
            is_admin = role == "LEITUNG"
            user, user_created = CustomUser.objects.update_or_create(
                email=email,
                defaults={
                    "first_name": name,
                    "is_active": True,
                    "is_staff": is_admin,
                    "is_superuser": is_admin,
                },
            )
            if user_created:
                user.set_password(demo_password)
                user.save(update_fields=["password"])
            _, profile_created = EmployeeProfile.objects.update_or_create(
                user=user,
                defaults={
                    "short_name": name,
                    "role_type": role,
                    "skills": skills,
                    "weekly_hours": weekly_hours,
                    "can_m": can_m,
                    "only_half_day": only_half_day,
                    "max_days_month": max_days_month,
                    "max_consecutive_days": 5,
                    "preferences": preferences,
                },
            )
            employees_created += int(user_created or profile_created)

        CustomUser.objects.filter(email__in=LEGACY_DEMO_EMAILS).update(is_active=False)

        today = timezone.localdate()
        next_monday = today + timedelta(days=7 - today.weekday())
        if (next_monday + timedelta(days=3)).strftime("%m-%d") == "12-31":
            next_monday += timedelta(days=7)
        groups_created = 0
        bookings_created = 0
        past_stays_created = 0
        for index, (name, guests, kitchen, dish, cleaning, info_text) in enumerate(DEMO_GROUPS):
            group, group_created = GroupProfile.objects.get_or_create(name=name)
            groups_created += int(group_created)

            _, stay_created = PastStay.objects.update_or_create(
                group=group,
                year=today.year - 1,
                defaults={
                    "guest_count": guests,
                    "k_count": kitchen,
                    "s_count": dish,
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
                    "info_text": info_text,
                },
            )
            bookings_created += int(booking_created)

        self.stdout.write(self.style.SUCCESS(
            f"Demo-Daten bereit: {employees_created} Teamprofile, {groups_created} Gruppen, "
            f"{past_stays_created} Beispielaufenthalte und {bookings_created} Buchungen neu angelegt."
        ))