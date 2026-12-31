from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from live.agents.date_options import LocalDateOptionAgent


@dataclass
class FormWorkflow:
    """Tracks completion order, deferred fields, and date options for one call."""

    fields: list[dict[str, str]]
    completed: set[str] = field(default_factory=set)
    deferred: list[str] = field(default_factory=list)
    offered_dates: list[str] = field(default_factory=list)
    current_field: str | None = None

    def __post_init__(self) -> None:
        if self.current_field is None:
            self.current_field = self._next_unfinished()

    @property
    def field_names(self) -> list[str]:
        return [field["name"] for field in self.fields]

    def get_next_field(self) -> dict[str, Any]:
        if self.current_field and self.current_field not in self.completed:
            field_info = self._field(self.current_field)
            if field_info:
                return {"field": field_info, "deferred": self.current_field in self.deferred}
        self.current_field = self._next_unfinished()
        field_info = self._field(self.current_field) if self.current_field else None
        return {"field": field_info, "deferred": bool(self.current_field and self.current_field in self.deferred)}

    def defer_field(self, field_name: str) -> dict[str, Any]:
        if field_name not in self.field_names:
            return {"success": 0, "reason": "unknown_field", "say_to_caller": "That field is not part of this form."}
        if field_name in self.completed:
            return {"success": 0, "reason": "already_completed", "say_to_caller": "That field is already saved. Tell me which unfinished field you want to skip."}
        if field_name not in self.deferred:
            self.deferred.append(field_name)

        next_active = next(
            (name for name in self.field_names if name not in self.completed and name not in self.deferred),
            None,
        )
        if next_active:
            self.current_field = next_active
            return {
                "success": 1,
                "deferred_field": field_name,
                "next_field": self._field(next_active),
                "deferred_fields": [self._field(name) for name in self.deferred],
                "say_to_caller": f"Okay, I will return to the {self._field(field_name)['label']} after the other fields.",
            }

        self.current_field = None
        pending = [name for name in self.field_names if name not in self.completed]
        return {
            "success": 1,
            "deferred_field": field_name,
            "must_choose_now": True,
            "fields_to_choose": [self._field(name) for name in pending],
            "say_to_caller": "All unfinished fields are deferred. Please choose which one you would like to fill now.",
        }

    def select_field_to_fill(self, field_name: str) -> dict[str, Any]:
        if field_name not in self.field_names or field_name in self.completed:
            return {
                "success": 0,
                "reason": "field_not_pending",
                "fields_to_choose": [self._field(name) for name in self.field_names if name not in self.completed],
                "say_to_caller": "Please choose one of the unfinished fields listed for this form.",
            }
        if field_name in self.deferred:
            self.deferred.remove(field_name)
        self.current_field = field_name
        return {"success": 1, "field": self._field(field_name), "say_to_caller": f"Okay, let's fill the {self._field(field_name)['label']} now."}

    def mark_completed(self, field_name: str) -> dict[str, Any]:
        if field_name in self.field_names:
            self.completed.add(field_name)
            if field_name in self.deferred:
                self.deferred.remove(field_name)
        self.current_field = self._next_unfinished()
        progress = self.get_next_field()
        progress["deferred_fields"] = [self._field(name) for name in self.deferred]
        return progress

    def get_field(self, name: str) -> dict[str, str] | None:
        return self._field(name)

    def offer_dates(self, date_agent: LocalDateOptionAgent) -> dict[str, Any]:
        dates = date_agent.get_three_options(set(self.offered_dates))
        if len(dates) < 3:
            return {
                "success": 0,
                "reason": "date_options_exhausted",
                "say_to_caller": "I have run out of suggested dates. Please tell me a date or date range you prefer, or I can arrange a handoff.",
            }
        self.offered_dates.extend(dates)
        return {
            "success": 1,
            "options": dates,
            "previously_offered_count": len(self.offered_dates) - len(dates),
            "say_to_caller": "Offer these three dates, then wait for the caller to choose or reject them.",
        }

    def _next_unfinished(self) -> str | None:
        active = next(
            (name for name in self.field_names if name not in self.completed and name not in self.deferred),
            None,
        )
        if active:
            return active
        return next((name for name in self.deferred if name not in self.completed), None)

    def _field(self, name: str | None) -> dict[str, str] | None:
        if name is None:
            return None
        return next((item.copy() for item in self.fields if item["name"] == name), None)
