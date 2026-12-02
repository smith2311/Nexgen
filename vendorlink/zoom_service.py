"""Small Zoom Server-to-Server OAuth client for VendorLink meetings."""

import base64
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class ZoomError(RuntimeError):
    """Raised when Zoom cannot authenticate or create/update a meeting."""


def _request(url, method="GET", payload=None, headers=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(url, data=body, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode() or "{}")
    except Exception as exc:
        raise ZoomError(f"Zoom request failed: {exc}") from exc


def access_token():
    account_id = os.getenv("VENDORLINK_ZOOM_ACCOUNT_ID", "").strip()
    client_id = os.getenv("VENDORLINK_ZOOM_CLIENT_ID", "").strip()
    client_secret = os.getenv("VENDORLINK_ZOOM_CLIENT_SECRET", "").strip()
    if not all((account_id, client_id, client_secret)):
        raise ZoomError("Zoom credentials are not configured.")
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    query = urlencode({"grant_type": "account_credentials", "account_id": account_id})
    data = _request(
        f"https://zoom.us/oauth/token?{query}",
        method="POST",
        headers={"Authorization": f"Basic {basic}"},
    )
    token = data.get("access_token")
    if not token:
        raise ZoomError("Zoom did not return an access token.")
    return token


def create_meeting(*, topic, agenda, start_time, duration_minutes, timezone_name, password="", invitees=()):
    token = access_token()
    return _request(
        "https://api.zoom.us/v2/users/me/meetings",
        method="POST",
        payload={
            "topic": topic,
            "type": 2,
            "start_time": start_time.isoformat(),
            "duration": duration_minutes,
            "timezone": timezone_name,
            "agenda": agenda,
            "password": password,
            "settings": {
                "join_before_host": False,
                "waiting_room": True,
                "meeting_invitees": [{"email": email} for email in invitees if email],
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )


def update_meeting(meeting_id, *, topic, agenda, start_time, duration_minutes, timezone_name):
    token = access_token()
    _request(
        f"https://api.zoom.us/v2/meetings/{meeting_id}",
        method="PATCH",
        payload={
            "topic": topic,
            "start_time": start_time.isoformat(),
            "duration": duration_minutes,
            "timezone": timezone_name,
            "agenda": agenda,
        },
        headers={"Authorization": f"Bearer {token}"},
    )


def delete_meeting(meeting_id):
    token = access_token()
    _request(
        f"https://api.zoom.us/v2/meetings/{meeting_id}",
        method="DELETE",
        headers={"Authorization": f"Bearer {token}"},
    )
