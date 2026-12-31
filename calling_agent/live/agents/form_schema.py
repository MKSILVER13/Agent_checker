from __future__ import annotations


FORM_FIELDS: tuple[dict[str, str], ...] = (
    {"name": "name", "label": "full name", "kind": "text"},
    {"name": "phone", "label": "phone number", "kind": "phone"},
    {"name": "email", "label": "email address", "kind": "email"},
    {"name": "appointment_preference", "label": "appointment preference", "kind": "date"},
)


class DummyFormSchemaAgent:
    """Small deterministic stand-in for a form service that describes its fields."""

    def get_form_schema(self) -> list[dict[str, str]]:
        return [field.copy() for field in FORM_FIELDS]
