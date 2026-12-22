import json

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import url_has_allowed_host_and_scheme


def is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def is_drawer_request(request):
    return is_htmx(request) and request.GET.get("drawer") == "1"


def drawer_redirect_response(request, fallback_url):
    next_url = request.GET.get("next", "")
    if not next_url or not url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        next_url = fallback_url
    return HttpResponse(status=204, headers={"HX-Redirect": next_url})


def add_toast_trigger(response, message, level="success"):
    response["HX-Trigger"] = json.dumps({"app:toast": {"message": message, "type": level}})
    return response


def render_oob_toast(message, level="error", request=None):
    toast_html = render_to_string(
        "common/_toast.html",
        {"message": message, "toast_type": level},
        request=request,
    )
    return f'<div id="toast-container" hx-swap-oob="beforeend">{toast_html}</div>'


def append_pending_absence_badges(request, response):
    from apps.absences.models import AbsenceRequest

    count = AbsenceRequest.objects.exclude(absence_type="KR").filter(status="PENDING").count() if request.user.is_staff else 0
    response.write(render_to_string("common/_pending_absences_badges.html", {
        "user": request.user, "pending_absences_count": count,
    }, request=request))
    return response
