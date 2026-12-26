"""Push notifications to the Hub app through the Apple Push Notification service (APNs)."""

import logging
import re
import time
from pathlib import Path

import httpx
import jwt

from src.env import APNS_KEY
from src.env import APNS_KEY_ID
from src.env import APNS_TEAM_ID

logger = logging.getLogger(__name__)

# Development-signed builds get sandbox tokens; a TestFlight build needs api.push.apple.com.
APNS_HOST = "https://api.sandbox.push.apple.com"
HUB_BUNDLE_ID = "org.mnalavadi.Hub"
DEVICE_TOKEN_PATH = Path(__file__).parent.parent / "data" / "push_device_token"
EXPIRY_SEC = 60 * 60


def save_device_token(token: str) -> None:
    """Store the phone's push token, replacing the previous one. Raises ValueError if it isn't hex."""
    if not re.fullmatch(r"[0-9a-fA-F]+", token):
        raise ValueError("device token must be a hex string")
    DEVICE_TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEVICE_TOKEN_PATH.write_text(token)


def send_push(title: str, body: str = "", transport: httpx.BaseTransport | None = None) -> None:
    """Alert the phone. Failures are only logged, so a push problem can't stop a solve."""
    try:
        _send(title, body, transport)
    except (OSError, ValueError, httpx.HTTPError, jwt.PyJWTError) as e:
        logger.error(f"Failed to push '{title}': {e}")


def _send(title: str, body: str, transport: httpx.BaseTransport | None) -> None:
    device_token = DEVICE_TOKEN_PATH.read_text()
    now = int(time.time())
    provider_token = jwt.encode(
        {"iss": APNS_TEAM_ID, "iat": now}, APNS_KEY, algorithm="ES256", headers={"kid": APNS_KEY_ID}
    )
    headers = {
        "authorization": f"bearer {provider_token}",
        "apns-topic": HUB_BUNDLE_ID,
        "apns-push-type": "alert",
        "apns-priority": "10",
        "apns-expiration": str(now + EXPIRY_SEC),
    }
    payload = {
        "aps": {"alert": {"title": title, "body": body}, "sound": "default", "mutable-content": 1},
        "app": "wordle",
    }
    with httpx.Client(http2=True, timeout=10, transport=transport) as client:
        response = client.post(f"{APNS_HOST}/3/device/{device_token}", json=payload, headers=headers)
    if response.status_code != 200:
        logger.error(f"APNs refused '{title}': {response.status_code} {response.text}")
