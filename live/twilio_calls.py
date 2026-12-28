from __future__ import annotations

import os
from urllib.parse import urlsplit

from twilio.rest import Client


def place_outbound_call(to_number: str):
    """Start a Twilio call and connect it directly to the live media stream."""
    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    api_key_sid = os.getenv("TWILIO_API_KEY_SID", "").strip()
    api_key_secret = os.getenv("TWILIO_API_KEY_SECRET", "").strip()
    from_number = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    public_base_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")

    if not account_sid:
        raise ValueError("Set TWILIO_ACCOUNT_SID in .env.")
    if not auth_token:
        raise ValueError(
            "Set the rotated TWILIO_AUTH_TOKEN in .env. The live stream uses it to verify Twilio."
        )
    if not from_number:
        raise ValueError("Set TWILIO_FROM_NUMBER to your Twilio phone number.")
    parsed_url = urlsplit(public_base_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise ValueError("PUBLIC_BASE_URL must be the current public HTTPS tunnel URL.")
    if not to_number.startswith("+"):
        raise ValueError("Give the destination phone number in E.164 format, starting with +.")

    if api_key_sid or api_key_secret:
        if not api_key_sid or not api_key_secret:
            raise ValueError("Set both TWILIO_API_KEY_SID and TWILIO_API_KEY_SECRET, or neither.")
        client = Client(api_key_sid, api_key_secret, account_sid)
    else:
        client = Client(account_sid, auth_token)

    return client.calls.create(
        to=to_number,
        from_=from_number,
        url=f"{public_base_url}/voice",
    )
