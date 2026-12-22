import uuid

from django.conf import settings
from django.db import models
from apps.users.models import EmployeeProfile
from apps.roster.models import MonthlyRoster

# Create your models here.
class AbsenceRequest(models.Model):
    TYPE_CHOICES = [
        ("U", "Urlaub"),
        ("F", "Freiwunsch"),
        ("SC", "Berufsschule / Seminar"),
        ("KR", "Krankheit"),
    ]
    STATUS_CHOICES = [
        ("PENDING", "Ausstehend"),
        ("APPROVED", "Genehmigt"),
        ("REJECTED", "Abgelehnt"),
    ]

    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="absences")
    absence_type = models.CharField(max_length=5, choices=TYPE_CHOICES)
    start_date = models.DateField("Von")
    end_date = models.DateField("Bis")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="PENDING")
    reason = models.CharField("Grund/Bemerkung", max_length=255, blank=True)
    acknowledged_by_staff = models.BooleanField("Von Staff zur Kenntnis genommen", default=False)

    def __str__(self):
        return f"{self.employee.short_name} - {self.get_absence_type_display()} ({self.start_date} bis {self.end_date}) [{self.status}]"


class WishBlock(models.Model):
    start_date = models.DateField("Von")
    end_date = models.DateField("Bis")
    reason = models.CharField("Grund/Bemerkung", max_length=255, blank=True)
    block_vacation = models.BooleanField("Auch Urlaubswünsche sperren", default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_wish_blocks",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_date", "id"]

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            from django.core.exceptions import ValidationError

            raise ValidationError({"end_date": "Das Ende darf nicht vor dem Beginn liegen."})

    def __str__(self):
        return f"{self.start_date:%d.%m.%Y} bis {self.end_date:%d.%m.%Y}"


class OpenShiftGap(models.Model):
    STATUS_OPEN = "OPEN"
    STATUS_CLOSED = "CLOSED"
    STATUS_CHOICES = [(STATUS_OPEN, "Offen"), (STATUS_CLOSED, "Geschlossen")]

    roster = models.ForeignKey(MonthlyRoster, on_delete=models.CASCADE, related_name="open_gaps")
    date = models.DateField()
    original_employee = models.ForeignKey(EmployeeProfile, on_delete=models.PROTECT, related_name="shift_gaps", null=True, blank=True)
    source_type = models.CharField(max_length=12, choices=[("KR", "Krankheit"), ("UNCOVERED", "Ungedeckt")], default="KR")
    missing_slot1 = models.CharField(max_length=10)
    missing_slot2 = models.CharField(max_length=10, default="-")
    missing_m = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["date", "id"]
        constraints = [models.UniqueConstraint(fields=["roster", "date", "original_employee"], condition=models.Q(original_employee__isnull=False), name="unique_gap_roster_date_employee")]

    @property
    def display_shift(self):
        codes = [code for code in (self.missing_slot1, self.missing_slot2) if code not in ("", "-")]
        if self.missing_m:
            codes.insert(0, "M")
        return "/".join(codes) or "Schicht"

    def __str__(self):
        original = self.original_employee.short_name if self.original_employee_id else "Ungedeckte Schicht"
        return f"{self.date}: {original} – {self.display_shift}"


class ReplacementRequest(models.Model):
    STATUS_PENDING = "PENDING"
    STATUS_ACCEPTED = "ACCEPTED"
    STATUS_DECLINED = "DECLINED"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Ausstehend"), (STATUS_ACCEPTED, "Zugesagt"),
        (STATUS_DECLINED, "Abgelehnt"), (STATUS_EXPIRED, "Bereits vergeben"),
    ]
    gap = models.ForeignKey(OpenShiftGap, on_delete=models.CASCADE, related_name="requests")
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="replacement_requests")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["gap", "employee"], name="unique_replacement_request_per_gap_employee")]

    def __str__(self):
        return f"{self.employee.short_name} → {self.gap} [{self.status}]"


def close_gap(gap, replacement):
    from django.db import transaction
    from django.utils import timezone
    from apps.roster.models import DailyShiftAssignment

    with transaction.atomic():
        locked_gap = OpenShiftGap.objects.select_for_update().get(pk=gap.pk)
        if locked_gap.status != OpenShiftGap.STATUS_OPEN:
            return False
        DailyShiftAssignment.objects.update_or_create(
            roster=locked_gap.roster, employee=replacement, date=locked_gap.date,
            defaults={
                "slot1": locked_gap.missing_slot1, "slot2": locked_gap.missing_slot2,
                "has_m": locked_gap.missing_m, "is_manually_edited": True,
            },
        )
        locked_gap.status = OpenShiftGap.STATUS_CLOSED
        locked_gap.closed_at = timezone.now()
        locked_gap.save(update_fields=["status", "closed_at"])
        pending_requests = list(locked_gap.requests.filter(status=ReplacementRequest.STATUS_PENDING).select_related("employee", "employee__user", "gap"))
        accepted_request = next((item for item in pending_requests if item.employee_id == replacement.pk), None)
        ReplacementRequest.objects.filter(pk__in=[item.pk for item in pending_requests]).update(
            status=ReplacementRequest.STATUS_EXPIRED, responded_at=timezone.now()
        )
        if accepted_request:
            ReplacementRequest.objects.filter(pk=accepted_request.pk).update(status=ReplacementRequest.STATUS_ACCEPTED)
        transaction.on_commit(lambda: _notify_expired_requests(pending_requests, accepted_request))
        return True


def _notify_expired_requests(pending_requests, accepted_request):
    from apps.common.notifications import notify_replacement_expired
    for item in pending_requests:
        if item.pk != getattr(accepted_request, "pk", None):
            notify_replacement_expired(item)
