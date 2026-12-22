from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

# Create your models here
DEFAULT_KITCHEN_THRESHOLDS = ((30, 1), (60, 2), (120, 3), (180, 4), (250, 5))
DEFAULT_HOUSEKEEPING_THRESHOLDS = ((0, 2), (40, 3), (80, 4), (120, 5))


def default_kitchen_thresholds():
    return [list(item) for item in DEFAULT_KITCHEN_THRESHOLDS]


def default_housekeeping_thresholds():
    return [list(item) for item in DEFAULT_HOUSEKEEPING_THRESHOLDS]


class EmailLog(models.Model):
    STATUS_CHOICES = (
        ('sent', 'Gesendet'),
        ('failed', 'Fehlgeschlagen'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='email_logs'
    )
    email = models.EmailField()
    subject = models.CharField(max_length=255)
    content = models.TextField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='sent')
    error_message = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.subject} an {self.email} ({self.status})"


class PushSubscription(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
    )
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    device_label = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Push-Gerät für {self.user}"


class GlobalSettings(models.Model):
    WEEKDAY_CHOICES = (
        (0, "Montag"), (1, "Dienstag"), (2, "Mittwoch"), (3, "Donnerstag"),
        (4, "Freitag"), (5, "Samstag"), (6, "Sonntag"),
    )

    timekeeping_start_date = models.DateField(
        "Globaler Zeiterfassungs-Start", null=True, blank=True,
        help_text="Monate/Tage vor diesem Datum zählen für alle Mitarbeitenden ohne eigenes Eintrittsdatum als nicht erfasst (0 Soll/Saldo).",
    )
    default_weekly_hours = models.DecimalField("Standard-Wochenstunden", max_digits=5, decimal_places=2, default=40.00)
    default_annual_vacation_days = models.PositiveIntegerField("Standard-Urlaubstage pro Jahr", default=26)
    default_max_days_month = models.PositiveIntegerField("Standard Max. Tage pro Monat", default=22)
    default_max_consecutive_days = models.PositiveIntegerField("Standard Max. Tage am Stück", default=5)
    kitchen_thresholds = models.JSONField("Küchenhelfer-Schwellen", default=default_kitchen_thresholds)
    double_service_guest_threshold = models.PositiveIntegerField(
        "Großgruppen-Schwelle für zusätzliche Dienste", default=150,
    )
    housekeeping_thresholds = models.JSONField("Hausputz-Schwellen", default=default_housekeeping_thresholds)
    office_enabled = models.BooleanField("Bürodienst planen", default=True)
    office_weekday = models.PositiveSmallIntegerField("Büro-Wochentag", choices=WEEKDAY_CHOICES, default=1)
    laundry_enabled = models.BooleanField("Wäschedienst planen", default=True)
    laundry_weekday = models.PositiveSmallIntegerField("Wäsche-Wochentag", choices=WEEKDAY_CHOICES, default=1)
    house_round_enabled = models.BooleanField("Hausrunde (HR) planen", default=True)
    staff_breakfast_enabled = models.BooleanField("Mitarbeiterfrühstück (M) planen", default=True)
    task_label_overrides = models.JSONField("Dienst-Bezeichnungen", default=dict, blank=True)
    role_label_overrides = models.JSONField("Rollen-Bezeichnungen", default=dict, blank=True)

    @classmethod
    def load(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings

    def __str__(self):
        return "Allgemeine Einstellungen"


class SchoolHoliday(models.Model):
    name = models.CharField("Name", max_length=100)
    start_date = models.DateField("Beginn")
    end_date = models.DateField("Ende")

    class Meta:
        ordering = ("start_date", "end_date", "name")

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "Das Ende darf nicht vor dem Beginn liegen."})

    @classmethod
    def is_holiday(cls, target_date):
        return cls.objects.filter(start_date__lte=target_date, end_date__gte=target_date).exists()

    def __str__(self):
        return self.name