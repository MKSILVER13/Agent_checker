from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _application_jwt(application_id: str, private_key_path: str) -> str:
    key_path = Path(private_key_path).expanduser()
    if not key_path.is_absolute():
        key_path = PROJECT_ROOT / key_path
    if not key_path.is_file():
        raise ValueError(f"Vonage private key file was not found: {key_path}")
    now = int(time.time())
    claims = {
        "application_id": application_id,
        "iat": now,
        "exp": now + 300,
        "jti": str(uuid.uuid4()),
        "acl": {"paths": {"/*/calls/**": {}}},
    }
    return jwt.encode(claims, key_path.read_bytes(), algorithm="RS256")


def place_outbound_call(to_number: str) -> dict:
    """Create a Vonage Voice API call that loads this app's NCCO answer webhook."""
    application_id = os.getenv("VONAGE_APPLICATION_ID", "").strip()
    private_key_path = os.getenv("VONAGE_PRIVATE_KEY_PATH", "").strip()
    from_number = os.getenv("VONAGE_FROM_NUMBER", "").strip()
    public_base_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    webhook_token = os.getenv("VONAGE_WEBHOOK_TOKEN", "").strip()
    api_base_url = os.getenv("VONAGE_API_BASE_URL", "https://api-ap.vonage.com").strip().rstrip("/")

    if not application_id:
        raise ValueError("Set VONAGE_APPLICATION_ID in .env (create a Voice-enabled Vonage Application).")
    if not private_key_path:
        raise ValueError("Set VONAGE_PRIVATE_KEY_PATH to the private.key generated for that application.")
    if not from_number:
        raise ValueError("Set VONAGE_FROM_NUMBER to a Vonage number enabled for Voice.")
    parsed_url = urlsplit(public_base_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise ValueError("PUBLIC_BASE_URL must be the current public HTTPS tunnel URL.")
    if not webhook_token:
        raise ValueError("Set VONAGE_WEBHOOK_TOKEN to a long random value used by the answer webhook and audio socket.")
    if not to_number.startswith("+"):
        raise ValueError("Give the destination phone number in E.164 format, starting with +.")

    answer_url = f"{public_base_url}/voice?{urlencode({'token': webhook_token})}"
    payload = {
        "to": [{"type": "phone", "number": to_number}],
        "from": {"type": "phone", "number": from_number.lstrip("+")},
        "answer_url": [answer_url],
        "answer_method": "GET",
    }
    token = _application_jwt(application_id, private_key_path)
    response = httpx.post(
        f"{api_base_url}/v1/calls",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )
    if response.is_error:
        raise RuntimeError(f"Vonage call request failed with HTTP {response.status_code}: {response.text[:1000]}")
    return response.json()
