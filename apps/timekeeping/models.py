from django.db import models
from django.utils import timezone

from apps.users.models import EmployeeProfile


class TimeEntry(models.Model):
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="time_entries")
    clock_in = models.DateTimeField("Kommen")
    clock_out = models.DateTimeField("Gehen", null=True, blank=True)
    note = models.CharField("Notiz", max_length=200, blank=True)

    @property
    def active_break(self):
        return self.breaks.filter(ended_at__isnull=True).order_by("-started_at").first()

    @property
    def break_seconds(self):
        end = self.clock_out or timezone.now()
        return sum(pause.duration_seconds(end) for pause in self.breaks.all())

    @property
    def break_display(self):
        minutes = round(self.break_seconds / 60)
        return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"

    @property
    def hours_worked(self):
        if not self.clock_in:
            return 0.0
        end = self.clock_out or timezone.now()
        worked_seconds = max(0, (end - self.clock_in).total_seconds() - self.break_seconds)
        return round(worked_seconds / 3600.0, 2)

    def __str__(self):
        return f"{self.employee.short_name}: {self.clock_in.strftime('%d.%m.%Y %H:%M')}"


class TimeBreak(models.Model):
    time_entry = models.ForeignKey(TimeEntry, on_delete=models.CASCADE, related_name="breaks")
    started_at = models.DateTimeField("Pausenbeginn")
    ended_at = models.DateTimeField("Pausenende", null=True, blank=True)

    def duration_seconds(self, until=None):
        end = self.ended_at or until or timezone.now()
        return max(0, (end - self.started_at).total_seconds())

    def __str__(self):
        return f"Pause: {self.time_entry}"
