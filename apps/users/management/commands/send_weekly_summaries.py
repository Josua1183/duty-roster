from django.core.management.base import BaseCommand
from apps.common.notifications import send_weekly_summaries


class Command(BaseCommand):
    help = "Sendet Mitarbeitenden ihre Schichtübersicht für die kommende Woche."

    def handle(self, *args, **options):
        sent = send_weekly_summaries()
        self.stdout.write(self.style.SUCCESS(f"Wochenübersichten versendet: {sent}"))
