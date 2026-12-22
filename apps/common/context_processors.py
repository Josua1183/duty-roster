from apps.absences.models import AbsenceRequest
from apps.common.models import GlobalSettings
from django.conf import settings
from urllib.parse import urlsplit, urlunsplit


def site_branding(request):
    return {
        "site_name": settings.SITE_NAME,
        "site_subtitle": settings.SITE_SUBTITLE,
        "org_name": settings.ORG_NAME,
        "imprint_url": settings.IMPRINT_URL,
        "privacy_contact_email": settings.PRIVACY_CONTACT_EMAIL,
        "privacy_hosting_info": settings.PRIVACY_HOSTING_INFO,
        "brand_color_500": settings.BRAND_COLOR_500,
        "brand_color_600": settings.BRAND_COLOR_600,
        "brand_color_700": settings.BRAND_COLOR_700,
    }


def display_label_overrides(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"task_label_overrides": {}, "role_label_overrides": {}}
    global_settings = GlobalSettings.load()
    return {
        "task_label_overrides": global_settings.task_label_overrides or {},
        "role_label_overrides": global_settings.role_label_overrides or {},
    }


def is_simple_mode_user(user):
    if not user or not user.is_authenticated or user.is_staff:
        return False
    profile = getattr(user, "profile", None)
    return bool(profile and profile.simple_mode)


def simple_mode(request):
    return {"simple_mode_active": is_simple_mode_user(getattr(request, "user", None))}


def navigation_badges(request):
    """Stellt globale Zähler für die Navigation bereit."""
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {"pending_absences_count": 0}
    if request.user.is_staff:
        return {
            "pending_absences_count": AbsenceRequest.objects.exclude(absence_type="KR").filter(status="PENDING").count(),
        }
    return {"pending_absences_count": 0}


def cap_widget(request):
    endpoint = settings.CAP_API_ENDPOINT
    widget_url = settings.CAP_WIDGET_URL
    if not widget_url and endpoint:
        parsed_endpoint = urlsplit(endpoint)
        widget_url = urlunsplit((parsed_endpoint.scheme, parsed_endpoint.netloc, '/assets/widget.js', '', ''))
    return {
        'cap_enabled': settings.CAP_ENABLED,
        'cap_api_endpoint': endpoint,
        'cap_widget_url': widget_url,
    }


def tailwind_cdn_fallback(request):
    app_css = settings.BASE_DIR / 'static' / 'css' / 'app.css'
    return {'tailwind_cdn_fallback': settings.DEBUG and not app_css.is_file()}
