import json
import logging
import urllib.error
import urllib.request

from django.conf import settings


logger = logging.getLogger(__name__)


def verify_cap_token(token: str) -> bool:
    if not settings.CAP_ENABLED:
        return True
    if not token:
        return False

    endpoint = (settings.CAP_API_ENDPOINT or '').rstrip('/')
    secret = settings.CAP_SECRET
    if not endpoint or not secret:
        logger.warning('Cap CAPTCHA verification is enabled but not fully configured.')
        return False

    request = urllib.request.Request(
        f'{endpoint}/siteverify',
        data=json.dumps({'secret': secret, 'response': token}).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read())
        return isinstance(result, dict) and result.get('success') is True
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError) as error:
        logger.warning('Cap CAPTCHA verification failed (%s).', type(error).__name__)
        return False