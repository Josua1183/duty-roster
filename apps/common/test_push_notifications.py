from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.absences.models import AbsenceRequest
from apps.common.models import PushSubscription
from apps.common.notifications import notify_absence_decision
from apps.users.models import CustomUser, EmployeeProfile


class PushDeliveryFallbackTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user("push-notifications@example.test", "password")
        self.profile = EmployeeProfile.objects.create(user=self.user, short_name="Alex")
        self.absence = AbsenceRequest.objects.create(
            employee=self.profile,
            absence_type="U",
            status="APPROVED",
            start_date=date(2027, 1, 10),
            end_date=date(2027, 1, 12),
        )

    @override_settings(
        TESTING=True,
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_ADMIN_EMAIL="mailto:push@example.test",
    )
    def test_successful_push_replaces_email_when_preferred(self):
        PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/alex", p256dh="key", auth="secret",
        )

        with patch("apps.common.notifications.Vapid.from_string", return_value=object()):
            with patch("apps.common.notifications.webpush") as mocked_push:
                with patch("apps.common.notifications.MailService.send_mail") as mocked_mail:
                    notify_absence_decision(self.absence)

        mocked_push.assert_called_once()
        self.assertEqual(mocked_push.call_args.kwargs["timeout"], 5)
        self.assertEqual(mocked_push.call_args.kwargs["vapid_claims"]["sub"], "mailto:push@example.test")
        mocked_mail.assert_not_called()

    @override_settings(
        TESTING=True,
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
    )
    def test_preference_off_sends_both_push_and_email(self):
        self.profile.prefer_push_over_email = False
        self.profile.save(update_fields=["prefer_push_over_email"])
        PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/alex", p256dh="key", auth="secret",
        )

        with patch("apps.common.notifications.Vapid.from_string", return_value=object()):
            with patch("apps.common.notifications.webpush") as mocked_push:
                with patch("apps.common.notifications.MailService.send_mail", return_value=True) as mocked_mail:
                    notify_absence_decision(self.absence)

        mocked_push.assert_called_once()
        mocked_mail.assert_called_once()

    @override_settings(
        TESTING=True,
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
    )
    def test_missing_subscription_falls_back_to_email(self):
        with patch("apps.common.notifications.webpush") as mocked_push:
            with patch("apps.common.notifications.MailService.send_mail", return_value=True) as mocked_mail:
                notify_absence_decision(self.absence)

        mocked_push.assert_not_called()
        mocked_mail.assert_called_once()

    @override_settings(
        TESTING=True,
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
    )
    def test_gone_subscription_is_deleted_and_email_fallback_is_sent(self):
        subscription = PushSubscription.objects.create(
            user=self.user, endpoint="https://push.example.test/expired", p256dh="key", auth="secret",
        )
        from pywebpush import WebPushException

        gone = WebPushException("gone")
        gone.response = SimpleNamespace(status_code=410)

        with patch("apps.common.notifications.Vapid.from_string", return_value=object()):
            with patch("apps.common.notifications.webpush", side_effect=gone):
                with patch("apps.common.notifications.MailService.send_mail", return_value=True) as mocked_mail:
                    notify_absence_decision(self.absence)

        self.assertFalse(PushSubscription.objects.filter(pk=subscription.pk).exists())
        mocked_mail.assert_called_once()