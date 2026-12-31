from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from live.validator import FormValidator, LiveCallState


class LiveFormStore:
    def __init__(self, state: LiveCallState, validator: FormValidator, required_fields: list[str] | None = None):
        self.state = state
        self.validator = validator
        self.required_fields = list(required_fields or ["name", "phone", "email", "appointment_preference"])
        self.state.record_path.parent.mkdir(parents=True, exist_ok=True)
        self.state.trace_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.state.record_path.exists():
            self.state.record_path.write_text("{}", encoding="utf-8")

    def save_confirmed_field(self, field_name: str, value: str, caller_confirmed: bool) -> dict[str, Any]:
        self.log("save_request", field=field_name, candidate=value, caller_confirmed=caller_confirmed)
        self.state.verified_values.pop(field_name, None)
        # A model-generated string such as "false" must not count as consent.
        if caller_confirmed is not True:
            return self._clarification_failure(field_name, "caller_confirmation_missing", "The caller has not confirmed the value yet.", "Read the value back and ask whether it is correct.")

        issues = self.validator.validate(field_name, value)
        if issues:
            issue_text = "; ".join(issue["message"] for issue in issues)
            codes = ",".join(issue["code"] for issue in issues)
            return self._clarification_failure(field_name, codes, issue_text, self._retry_prompt(field_name, issues))

        retry_count = self.state.storage_failures.get(field_name, 0)
        if retry_count >= 2:
            return {"success": 0, "reason": "storage_write_failed", "retryable": False, "handoff": True,
                    "say_to_caller": "The save retry limit was reached. The form is incomplete and needs help."}
        try:
            record = self.read()
            record[field_name] = value.strip()
            self._write(record)
            self.log("save_attempt", field=field_name, attempt=retry_count + 1, tool_response=1, value=value.strip())
        except (OSError, ValueError) as exc:
            retry_count += 1
            self.state.storage_failures[field_name] = retry_count
            self.log("save_attempt", field=field_name, attempt=retry_count, tool_response=0, error=str(exc))
            if retry_count < 2:
                return {"success": 0, "reason": "storage_write_failed", "retryable": True, "say_to_caller": "I understood that, but the form did not save. I will try once more."}
            return {"success": 0, "reason": "storage_write_failed", "retryable": False, "handoff": True, "say_to_caller": "I could not save that safely. I will mark the form incomplete and arrange help."}

        try:
            saved_record = self.read()
        except (OSError, ValueError) as exc:
            self.log("readback_failed", field=field_name, error=type(exc).__name__)
            return {"success": 0, "reason": "readback_failed", "retryable": False, "handoff": True,
                    "say_to_caller": "I could not verify the saved record. The form is incomplete and needs help."}
        if saved_record.get(field_name) != value.strip():
            # A single corrective write is attempted after a failed readback check.
            self.log("readback_mismatch", field=field_name, expected=value.strip(), actual=saved_record.get(field_name))
            try:
                saved_record[field_name] = value.strip()
                self._write(saved_record)
            except (OSError, ValueError) as exc:
                self.log("corrective_write_failed", field=field_name, error=str(exc))
                return {"success": 0, "reason": "readback_mismatch", "retryable": False, "handoff": True, "say_to_caller": "I could not verify that it saved, so I will arrange help rather than mark it complete."}
            try:
                saved_record = self.read()
            except (OSError, ValueError) as exc:
                self.log("readback_failed", field=field_name, error=type(exc).__name__)
                return {"success": 0, "reason": "readback_failed", "retryable": False, "handoff": True,
                        "say_to_caller": "I could not verify the saved record. The form is incomplete and needs help."}
        verified = saved_record.get(field_name) == value.strip()
        self.log("readback", field=field_name, actual=saved_record.get(field_name), verified=verified)
        if not verified:
            return {"success": 0, "reason": "readback_mismatch", "retryable": False, "handoff": True, "say_to_caller": "I could not verify that it saved, so I will arrange help rather than mark it complete."}
        self.state.verified_values[field_name] = value.strip()
        return {"success": 1, "field": field_name, "saved_value": saved_record[field_name], "verified": True}

    def read(self) -> dict[str, Any]:
        record = json.loads(self.state.record_path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("Form record must be a JSON object")
        return record

    def check_form_complete(self) -> dict[str, Any]:
        try:
            record = self.read()
        except (OSError, ValueError) as exc:
            self.log("completion_check", complete=False, error=type(exc).__name__)
            return {"complete": False, "field_issues": {"_record": ["record_unreadable"]}, "saved_fields": []}
        problems: dict[str, list[str]] = {}
        for field_name in self.required_fields:
            issues = self.validator.validate(field_name, str(record.get(field_name, "")))
            if issues:
                problems[field_name] = [issue["code"] for issue in issues]
            elif field_name not in self.state.verified_values:
                problems[field_name] = ["not_verified_in_this_call"]
            elif record.get(field_name) != self.state.verified_values[field_name]:
                problems[field_name] = ["verified_value_mismatch"]
        result = {"complete": not problems, "field_issues": problems, "saved_fields": sorted(record)}
        self.log("completion_check", complete=result["complete"], field_issues=problems)
        return result

    def log(self, event: str, **details: Any) -> None:
        record = {"at": datetime.now(timezone.utc).isoformat(), "call_sid": self.state.call_sid, "event": event, **details}
        with self.state.trace_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _write(self, record: dict[str, Any]) -> None:
        temporary = self.state.record_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.state.record_path)

    def _clarification_failure(self, field_name: str, code: str, evidence: str, prompt: str) -> dict[str, Any]:
        count = self.state.clarification_failures.get(field_name, 0) + 1
        self.state.clarification_failures[field_name] = count
        self.log("validator_reject", field=field_name, issue=code, evidence=evidence, clarification_round=count)
        handoff = count >= 3
        return {
            "success": 0,
            "reason": code,
            "evidence": evidence,
            "clarification_round": count,
            "handoff": handoff,
            "say_to_caller": "I could not safely confirm that field after two clarification attempts. I will mark the form incomplete and arrange help." if handoff else prompt,
        }

    @staticmethod
    def _retry_prompt(field_name: str, issues: list[dict[str, str]]) -> str:
        if any(issue["code"] == "invalid_phone_length" for issue in issues):
            return "I may have missed a digit. Could you repeat your phone number slowly?"
        if any(issue["code"] == "invalid_email" for issue in issues):
            return "I may have misheard your email. Could you spell it out, including the part after at?"
        if any(issue["code"] == "empty_value" for issue in issues):
            return f"I did not get your {field_name.replace('_', ' ')}. Could you repeat it?"
        return f"Could you clarify your {field_name.replace('_', ' ')} so I can save it correctly?"
