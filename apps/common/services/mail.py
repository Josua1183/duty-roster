# apps/common/services/mail.py
import re
import logging
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.conf import settings
from apps.common.models import EmailLog

logger = logging.getLogger(__name__)


class MailService:
    @staticmethod
    def send_mail(
        to_email: str,
        subject: str,
        template_name: str,
        context: dict | None = None,
        user=None
    ) -> bool:
        """
        Universelle Render- und Versand-Engine für alle Apps.
        """
        # 1. Defaults mit übergebenem Context mergen
        frontend_url = (getattr(settings, 'FRONTEND_URL', '') or '').strip().rstrip('/')
        if not frontend_url:
            hosts = [h for h in getattr(settings, 'ALLOWED_HOSTS', []) if h and h != '*']
            frontend_url = f"https://{hosts[0]}" if (hosts and not getattr(settings, 'DEBUG', True)) else 'http://localhost:8000'
        ctx = {
            'project_name': settings.SITE_NAME,
            'site_name': settings.SITE_NAME,
            'site_subtitle': settings.SITE_SUBTITLE,
            'org_name': settings.ORG_NAME,
            'imprint_url': settings.IMPRINT_URL,
            'privacy_contact_email': settings.PRIVACY_CONTACT_EMAIL,
            'privacy_hosting_info': settings.PRIVACY_HOSTING_INFO,
            'frontend_url': frontend_url,
            'user': user,
            **(context or {})
        }

        # 2. Template rendern & HTML bereinigen
        try:
            html_body = render_to_string(template_name, ctx)
            plain_body = strip_tags(html_body)
        except Exception as e:
            logger.error(f"Fehler beim Rendern des E-Mail-Templates '{template_name}': {e}")
            return False

        # 3. Tokens für das Logging zensieren
        safe_content = re.sub(r'token=[^&\s"\'>]+', 'token=[REDACTED]', html_body)

        # 4. E-Mail vorbereiten
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL')
        msg = EmailMultiAlternatives(
            subject=subject,
            body=plain_body,
            from_email=from_email,
            to=[to_email]
        )
        msg.attach_alternative(html_body, "text/html")

        # 5. Senden & Loggen (mit Fehlerbehandlung)
        try:
            msg.send(fail_silently=False)
            EmailLog.objects.create(
                email=to_email,
                subject=subject,
                content=safe_content,
                user=user,
                status='sent'
            )
            return True
        except Exception as e:
            logger.error(f"E-Mail an '{to_email}' konnte nicht gesendet werden. Fehler: {e}")
            EmailLog.objects.create(
                email=to_email,
                subject=subject,
                content=safe_content,
                user=user,
                status='failed',
                error_message=str(e)
            )
            return False