from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


ALLOWED_FIELDS = {"name", "phone", "email", "appointment_preference"}


@dataclass
class LiveCallState:
    call_sid: str
    record_path: Any
    trace_path: Any
    phone_digits: int = 11
    clarification_failures: dict[str, int] = field(default_factory=dict)
    storage_failures: dict[str, int] = field(default_factory=dict)
    verified_values: dict[str, str] = field(default_factory=dict)


class FormValidator:
    """Deterministic checks run by the independent validator role."""

    def __init__(self, phone_digits: int = 11):
        self.phone_digits = phone_digits

    def validate(self, field_name: str, value: str) -> list[dict[str, str]]:
        issues: list[dict[str, str]] = []
        value = value.strip()
        if field_name not in ALLOWED_FIELDS:
            return [{"code": "unknown_field", "message": "That field is not part of this form."}]
        if not value:
            return [{"code": "empty_value", "message": f"The {field_name.replace('_', ' ')} is empty."}]
        if field_name == "phone":
            digit_count = len(re.sub(r"\D", "", value))
            if digit_count != self.phone_digits:
                issues.append({"code": "invalid_phone_length", "message": f"Expected {self.phone_digits} digits; received {digit_count}."})
        elif field_name == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            issues.append({"code": "invalid_email", "message": "The email address does not have a recognizable email format."})
        elif field_name == "appointment_preference" and len(value) < 3:
            issues.append({"code": "incomplete_preference", "message": "The appointment preference is too short to use."})
        # Names are intentionally not rejected for being one word or unfamiliar.
        return issues
