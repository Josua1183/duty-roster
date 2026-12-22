from django.db import models
from apps.users.models import EmployeeProfile

# Create your models here.
class MonthlyRoster(models.Model):
    year = models.PositiveIntegerField()
    month = models.PositiveIntegerField()
    is_published = models.BooleanField("Für alle freigegeben", default=False)
    published_notified_at = models.DateTimeField(null=True, blank=True)

    # NEU: Der Berechnungs-Status
    STATUS_CHOICES = [
        ("EMPTY", "Noch kein Plan vorhanden"),
        ("CALCULATING", "Berechnung läuft..."),
        ("READY", "Berechnet & Bereit"),
        ("FAILED", "Fehler bei Berechnung"),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="EMPTY")
    error_message = models.TextField(blank=True)  # Speichert Warnungen oder Fehler

    class Meta:
        unique_together = ("year", "month")


class DailyShiftAssignment(models.Model):
    roster = models.ForeignKey(MonthlyRoster, on_delete=models.CASCADE, related_name="shifts")
    date = models.DateField()
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE)

    # Die beiden Slots unseres Solvers
    slot1 = models.CharField(max_length=10, default="F")  # z.B. "KL", "HR", "K", "S", "FD", "P"
    slot2 = models.CharField(max_length=10, default="-")  # z.B. "P", "H", "K", "-"
    has_m = models.BooleanField("Mitarbeiterfrühstück", default=False)
    is_manually_edited = models.BooleanField("Manuell überschrieben", default=False)

    @property
    def display_code(self):
        """Erzeugt genau das Kürzel wie im alten Plan (z.B. 'HR/P', 'M/K' oder 'kr')"""
        def _fmt(code: str) -> str:
            if code == "P_gruen":
                return "P (Azubi)"
            if code in ("KR", "kr"):
                return "kr"
            return code

        s1 = self.slot1 or "-"
        s2 = self.slot2 or "-"

        if s1 in ("F", "-") and s2 in ("-", ""):
            code = "F" if s1 == "F" else "-"
        elif s1 in ("U", "SC", "KR", "kr", "P_gruen") and s2 in (s1, "-", ""):
            code = _fmt(s1)
        elif s1 == s2:
            code = _fmt(s1)
        elif s2 == "-":
            code = f"{_fmt(s1)}/-"
        else:
            code = f"{_fmt(s1)}/{_fmt(s2)}"
        return f"M/{code}" if self.has_m else code

    @property
    def color_key(self) -> str:
        """Bestimmt den Schlüssel für die Hintergrundfarbe (has_m => M, sonst slot1)."""
        if self.has_m:
            return "M"
        if (self.slot1 or "").upper() == "KR":
            return "KR"
        return self.slot1 or "-"