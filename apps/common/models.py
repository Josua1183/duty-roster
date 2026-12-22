from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

# Create your models here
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
    timekeeping_start_date = models.DateField(
        "Globaler Zeiterfassungs-Start", null=True, blank=True,
        help_text="Monate/Tage vor diesem Datum zählen für alle Mitarbeitenden ohne eigenes Eintrittsdatum als nicht erfasst (0 Soll/Saldo).",
    )
    default_weekly_hours = models.DecimalField("Standard-Wochenstunden", max_digits=5, decimal_places=2, default=40.00)
    default_annual_vacation_days = models.PositiveIntegerField("Standard-Urlaubstage pro Jahr", default=26)
    default_max_days_month = models.PositiveIntegerField("Standard Max. Tage pro Monat", default=22)
    default_max_consecutive_days = models.PositiveIntegerField("Standard Max. Tage am Stück", default=5)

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