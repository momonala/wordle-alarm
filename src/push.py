"""Alerts to the Hub app, sent through service-monitor, which holds the Apple push key."""

import logging

import httpx

from src.config import SERVICE_MONITOR_URL

logger = logging.getLogger(__name__)

HUB_APP_ID = "wordle"
EXPIRY_SEC = 60 * 60


def send_push(title: str, body: str = "", transport: httpx.BaseTransport | None = None) -> None:
    """Alert the phone. Failures are only logged, so a push problem can't stop a solve."""
    alert = {"message": f"{title}\n{body}", "app": HUB_APP_ID, "expires_in": EXPIRY_SEC}
    try:
        with httpx.Client(timeout=15, transport=transport) as client:
            client.post(f"{SERVICE_MONITOR_URL}/api/alert", json=alert).raise_for_status()
    except httpx.HTTPError as e:
        logger.error(f"Failed to push '{title}': {e}")
