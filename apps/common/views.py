import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import GlobalSettingsForm, SchoolHolidayForm
from .models import GlobalSettings, PushSubscription, SchoolHoliday


def privacy(request):
    return render(request, "common/privacy.html", {"contact_email": settings.PRIVACY_CONTACT_EMAIL})


def pwa_manifest(request):
    return JsonResponse({
        "name": settings.SITE_NAME,
        "short_name": settings.SITE_NAME,
        "id": "/",
        "scope": "/",
        "start_url": "/home/",
        "display": "standalone",
        "theme_color": settings.BRAND_COLOR_600,
        "background_color": "#f8fafc",
        "icons": [{
            "src": "/static/img/dutyroster-mark.svg",
            "sizes": "any",
            "type": "image/svg+xml",
        }],
    }, content_type="application/manifest+json")


def service_worker(request):
    response = HttpResponse(
        """// No fetch handler: keep pages and POST requests live; do not cache them.
self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (error) {
    payload = {};
  }
  const title = payload.title || """ + json.dumps(settings.SITE_NAME) + """;
  const options = {
    body: payload.body || '',
    icon: '/static/img/dutyroster-mark.svg',
    data: { url: payload.url || '/home/' },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || '/home/', self.location.origin);
  if (target.origin !== self.location.origin) {
    target.href = new URL('/home/', self.location.origin).href;
  }
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
    const client = clients.find((windowClient) => new URL(windowClient.url).origin === target.origin);
    if (client) {
      return client.navigate(target.href).then((navigatedClient) => (navigatedClient || client).focus());
    }
    return self.clients.openWindow(target.href);
  }));
});
""",
        content_type="application/javascript",
    )
    response["Cache-Control"] = "no-cache"
    return response


def _json_payload(request):
    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


@login_required
@require_POST
def push_subscribe(request):
    payload = _json_payload(request)
    subscription = payload.get("subscription", payload) if payload else None
    if not isinstance(subscription, dict):
        return JsonResponse({"error": "Ungültige JSON-Daten."}, status=400)

    keys = subscription.get("keys") or {}
    endpoint = subscription.get("endpoint")
    p256dh = keys.get("p256dh") if isinstance(keys, dict) else None
    auth = keys.get("auth") if isinstance(keys, dict) else None
    if not all(isinstance(value, str) and value for value in (endpoint, p256dh, auth)):
        return JsonResponse({"error": "Push-Endpunkt oder Schlüssel fehlen."}, status=400)

    device_label = payload.get("device_label", "") if payload else ""
    if not isinstance(device_label, str):
        device_label = ""
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "p256dh": p256dh,
            "auth": auth,
            "device_label": device_label[:255],
        },
    )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def push_unsubscribe(request):
    payload = _json_payload(request)
    subscription = payload.get("subscription", {}) if payload else {}
    if not isinstance(subscription, dict):
        subscription = {}
    endpoint = (payload or {}).get("endpoint") or subscription.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint:
        return JsonResponse({"error": "Push-Endpunkt fehlt."}, status=400)

    deleted, _ = PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
    return JsonResponse({"ok": True, "removed": bool(deleted)})


@login_required
@require_POST
def push_test(request):
    if not settings.VAPID_PUBLIC_KEY or not settings.VAPID_PRIVATE_KEY:
        return JsonResponse({"error": "Push-Benachrichtigungen sind nicht konfiguriert."}, status=503)

    if not PushSubscription.objects.filter(user=request.user).exists():
        return JsonResponse({"error": "Für dieses Gerät ist kein Push-Abonnement vorhanden."}, status=404)

    from .notifications import send_push_to_user

    sent = send_push_to_user(
        request.user,
        "Test-Benachrichtigung",
        "Deine Handy-Benachrichtigungen sind eingerichtet.",
        "/profil/",
    )
    if not sent:
        return JsonResponse({
            "error": "Der Test-Push konnte nicht gesendet werden. Bitte prüfe die VAPID-Konfiguration und das Push-Abonnement.",
            "sent": 0,
        }, status=502)
    return JsonResponse({"ok": True, "sent": sent})


@user_passes_test(lambda user: user.is_authenticated and user.is_staff)
def global_settings(request):
    settings_object = GlobalSettings.load()
    form = GlobalSettingsForm(instance=settings_object)
    holiday_form = SchoolHolidayForm(prefix="holiday")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_school_holiday":
            holiday_form = SchoolHolidayForm(request.POST, prefix="holiday")
            if holiday_form.is_valid():
                holiday_form.save()
                messages.success(request, "Schulferien wurden angelegt.")
                return redirect("global_settings")
        elif action == "delete_school_holiday":
            holiday = get_object_or_404(SchoolHoliday, pk=request.POST.get("school_holiday_id"))
            holiday.delete()
            messages.success(request, "Schulferien wurden gelöscht.")
            return redirect("global_settings")
        else:
            form = GlobalSettingsForm(request.POST, instance=settings_object)
            if form.is_valid():
                form.save()
                messages.success(request, "Allgemeine Einstellungen wurden gespeichert.")
                return redirect("global_settings")
    return render(request, "common/global_settings.html", {
        "form": form,
        "holiday_form": holiday_form,
        "school_holidays": SchoolHoliday.objects.all(),
    })
