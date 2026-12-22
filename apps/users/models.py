from datetime import date
from decimal import Decimal

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class CustomUserManager(BaseUserManager):
    """Manager für CustomUser, der E-Mail statt Username verwendet."""

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Die E-Mail-Adresse muss angegeben werden.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra_fields)


def default_weekdays():
    return [0, 1, 2, 3, 4, 5, 6]


class CustomUser(AbstractUser):
    """Benutzermodell, das E-Mail statt Username verwendet."""
    username = None
    email = models.EmailField("E-Mail", unique=True)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = "Benutzer"
        verbose_name_plural = "Benutzer"

    objects = CustomUserManager()

    def __str__(self):
        return self.email


class EmployeeProfile(models.Model):
    ROLE_CHOICES = [
        ("FSJ", "FSJ / BFD (100% Vollzeit)"), ("AZUBI", "Auszubildende(r)"),
        ("LEITUNG", "Hausvater / Verwaltung (nur im Notfall)"),
        ("CHEF", "Küchenchefin / Leitung"), ("FEST", "Festangestellt"),
        ("PART_TIME", "Teilzeit (z.B. Halbtags)"), ("FERIE", "Ferienhelfer / Ehemalige"),
        ("MINI", "Minijobber"), ("ORT", "Ortshelfer / Gemeinde (auf Abruf)"),
    ]
    user = models.OneToOneField(CustomUser, on_delete=models.CASCADE, related_name="profile")
    short_name = models.CharField("Kürzel/Vorname", max_length=20)
    birth_date = models.DateField("Geburtsdatum", null=True, blank=True)
    employment_start_date = models.DateField("Einsatz-/Erfassungsbeginn", null=True, blank=True)
    employment_end_date = models.DateField("Einsatz-/Erfassungsende", null=True, blank=True)
    role_type = models.CharField("Rolle", max_length=15, choices=ROLE_CHOICES, default="FSJ")
    skills = models.JSONField("Fähigkeiten", default=list)
    can_m = models.BooleanField("Kann Mitarbeiterfrühstück (M)", default=False)
    weekly_hours = models.DecimalField("Wochenstunden (Soll)", max_digits=5, decimal_places=2, default=40.00)
    annual_vacation_days = models.PositiveIntegerField("Urlaubstage pro Jahr", default=26)
    max_days_month = models.PositiveIntegerField("Max. Tage pro Monat", default=22)
    max_consecutive_days = models.PositiveIntegerField("Max. Tage am Stück", default=5)
    simple_mode = models.BooleanField("Einfacher Modus (große, schlichte Handy-Ansicht)", default=False)
    allowed_weekdays = models.JSONField("Erlaubte Wochentage (0=Mo..6=So)", default=default_weekdays)
    availability_periods = models.JSONField(
        "Verfügbarkeitszeiträume", default=list, blank=True,
        help_text="Für Ferienhelfer: Datumsbereiche, in denen die Person eingeplant werden kann.",
    )
    only_half_day = models.BooleanField("Nur Halbtags (bis 14 Uhr)", default=False)
    preferences = models.JSONField(
        "Aufgaben-Präferenzen (z.B. {\"K\": 2, \"H\": 3})", default=dict,
        help_text="Tastaturkürzel: Kosten pro Schicht. 0 = bevorzugt, höher = weniger bevorzugt."
    )
    email_on_roster_publish = models.BooleanField("E-Mail bei Dienstplan-Veröffentlichung", default=True)
    email_on_replacement_request = models.BooleanField("E-Mail bei Ersatzanfrage", default=True)
    email_on_absence_decision = models.BooleanField("E-Mail bei Entscheidung über Abwesenheit", default=True)
    email_weekly_summary = models.BooleanField("Wöchentliche Schichtübersicht", default=False)
    prefer_push_over_email = models.BooleanField("Keine E-Mails bei aktivem Handy-Push", default=True)
    invitation_sent_at = models.DateTimeField("Einladung gesendet am", null=True, blank=True)

    def can_be_deleted(self, requesting_user=None):
        """Only delete accounts with no history, never the current or a superuser."""
        if self.user.is_superuser or (requesting_user and self.user_id == requesting_user.pk):
            return False
        from apps.absences.models import AbsenceRequest, OpenShiftGap, ReplacementRequest
        from apps.roster.models import DailyShiftAssignment
        from apps.timekeeping.models import TimeEntry

        return not any((
            DailyShiftAssignment.objects.filter(employee=self).exists(),
            TimeEntry.objects.filter(employee=self).exists(),
            AbsenceRequest.objects.filter(employee=self).exists(),
            OpenShiftGap.objects.filter(original_employee=self).exists(),
            ReplacementRequest.objects.filter(employee=self).exists(),
        ))

    @property
    def is_verified(self):
        return self.user.has_usable_password()

    def is_minor_on(self, target_date: date) -> bool:
        """Return whether the employee is under 18 on the given calendar day."""
        if self.birth_date is None:
            return False
        try:
            eighteenth_birthday = self.birth_date.replace(year=self.birth_date.year + 18)
        except ValueError:  # 29. Februar in einem Nicht-Schaltjahr
            eighteenth_birthday = self.birth_date.replace(year=self.birth_date.year + 18, day=28)
        return target_date < eighteenth_birthday

    def is_available_on(self, day):
        """Prüft Beschäftigungsgrenzen und die Ferienhelfer-Verfügbarkeit für einen Tag."""
        if self.employment_start_date and day < self.employment_start_date:
            return False
        if self.employment_end_date and day > self.employment_end_date:
            return False
        if self.role_type != "FERIE":
            return True
        return any(period["start"] <= day.isoformat() <= period["end"] for period in self.availability_periods)

    def get_weekly_hours_on(self, target_date: date) -> Decimal:
        changes = getattr(self, "_weekly_hours_changes_cache", None)
        if changes is None:
            changes = list(self.hours_changes.order_by("effective_from"))
            self._weekly_hours_changes_cache = changes
        weekly_hours = self.weekly_hours
        for change in changes:
            if change.effective_from > target_date:
                break
            weekly_hours = change.weekly_hours
        return weekly_hours

    def __str__(self):
        return f"{self.short_name} ({self.get_role_type_display()})"


class WeeklyHoursChange(models.Model):
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="hours_changes")
    effective_from = models.DateField("Gültig ab")
    weekly_hours = models.DecimalField("Neue Wochenstunden", max_digits=5, decimal_places=2)

    class Meta:
        ordering = ("effective_from",)
        constraints = [
            models.UniqueConstraint(fields=("employee", "effective_from"), name="unique_employee_hours_change_date"),
        ]

    def save(self, *args, **kwargs):
        employee = self.employee
        result = super().save(*args, **kwargs)
        employee.__dict__.pop("_weekly_hours_changes_cache", None)
        return result

    def delete(self, *args, **kwargs):
        employee = self.employee
        result = super().delete(*args, **kwargs)
        employee.__dict__.pop("_weekly_hours_changes_cache", None)
        return result

    def __str__(self):
        return f"{self.employee.short_name}: {self.effective_from:%d.%m.%Y} – {self.weekly_hours} h"


class RecurringSlotPreference(models.Model):
    WEEKDAY_CHOICES = (
        (0, "Montag"), (1, "Dienstag"), (2, "Mittwoch"), (3, "Donnerstag"),
        (4, "Freitag"), (5, "Samstag"), (6, "Sonntag"),
    )
    PART_OF_DAY_CHOICES = (
        ("MORNING", "Vormittag"), ("AFTERNOON", "Nachmittag"), ("FULL", "Ganzer Tag"),
    )

    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="slot_preferences")
    weekday = models.PositiveSmallIntegerField(
        "Wochentag", choices=WEEKDAY_CHOICES,
        validators=(MinValueValidator(0), MaxValueValidator(6)),
    )
    part_of_day = models.CharField("Tageshälfte", max_length=10, choices=PART_OF_DAY_CHOICES)
    reason = models.CharField("Grund", max_length=100, blank=True)
    pause_in_school_holidays = models.BooleanField("Pause in Schulferien", default=True)

    class Meta:
        ordering = ("weekday", "part_of_day", "id")

    def __str__(self):
        return f"{self.employee.short_name}: {self.get_weekday_display()} {self.get_part_of_day_display()}"
