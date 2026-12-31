import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live.agents.date_options import LocalDateOptionAgent
from live.agents.form_schema import DummyFormSchemaAgent
from live.store import LiveFormStore
from live.validator import FormValidator, LiveCallState
from live.workflow import FormWorkflow


class FormFlowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.state = LiveCallState("test-call", root / "record.json", root / "trace.jsonl")
        self.store = LiveFormStore(self.state, FormValidator())

    def fill(self):
        for field, value in {"name": "Example Caller", "phone": "01234567890", "email": "caller@example.com", "appointment_preference": "Next Monday"}.items():
            self.assertEqual(self.store.save_confirmed_field(field, value, True)["success"], 1)

    def test_completion_requires_verified_values_and_detects_later_changes(self):
        self.assertFalse(self.store.check_form_complete()["complete"])
        self.fill()
        self.assertTrue(self.store.check_form_complete()["complete"])
        record = self.store.read()
        record["name"] = "Different Valid Name"
        self.store._write(record)
        result = self.store.check_form_complete()
        self.assertFalse(result["complete"])
        self.assertIn("verified_value_mismatch", result["field_issues"]["name"])

    def test_confirmation_must_be_boolean_true_and_invalid_fields_do_not_save(self):
        for value in (False, "false", "true"):
            result = self.store.save_confirmed_field("name", "Example", value)
            self.assertEqual(result["success"], 0)
        self.assertEqual(self.store.read(), {})
        self.assertEqual(self.store.save_confirmed_field("phone", "123", True)["success"], 0)
        self.assertEqual(self.store.save_confirmed_field("unknown", "Example", True)["success"], 0)

    def test_storage_failure_retries_once_then_hands_off(self):
        with patch.object(self.store, "_write", side_effect=OSError("test write failure")) as write:
            self.assertTrue(self.store.save_confirmed_field("name", "Example", True)["retryable"])
            result = self.store.save_confirmed_field("name", "Example", True)
            self.assertTrue(result["handoff"])
            self.assertFalse(result["retryable"])
            self.assertTrue(self.store.save_confirmed_field("name", "Example", True)["handoff"])
            self.assertEqual(write.call_count, 2)
        self.assertFalse(self.store.check_form_complete()["complete"])

    def test_misleading_write_is_corrected_and_persistent_mismatch_hands_off(self):
        original_write = self.store._write
        with patch.object(self.store, "_write", side_effect=[None, None]):
            result = self.store.save_confirmed_field("name", "Example", True)
            self.assertTrue(result["handoff"])
            self.assertNotIn("name", self.state.verified_values)
        attempts = []
        def drop_first_write(record):
            attempts.append(record)
            if len(attempts) > 1:
                original_write(record)
        with patch.object(self.store, "_write", side_effect=drop_first_write):
            result = self.store.save_confirmed_field("name", "Example", True)
            self.assertEqual(result["success"], 1)
            self.assertEqual(len(attempts), 2)

    def test_corrupt_or_unconfirmed_record_never_completes(self):
        for payload in ("{", "[]"):
            self.state.record_path.write_text(payload)
            self.assertFalse(self.store.check_form_complete()["complete"])
        self.store._write({"name": "Example"})
        self.assertIn("not_verified_in_this_call", self.store.check_form_complete()["field_issues"]["name"])

    def test_failed_readback_is_reported_without_claiming_success(self):
        with patch.object(self.store, "read", side_effect=[{}, ValueError("corrupt record")]):
            result = self.store.save_confirmed_field("name", "Example", True)
            self.assertEqual(result["success"], 0)
            self.assertTrue(result["handoff"])

    def test_all_deferred_fields_require_a_selection_and_date_options_do_not_repeat(self):
        workflow = FormWorkflow(DummyFormSchemaAgent().get_form_schema())
        for field in workflow.field_names:
            result = workflow.defer_field(field)
        self.assertTrue(result["must_choose_now"])
        self.assertEqual(workflow.select_field_to_fill("email")["success"], 1)
        self.assertEqual(workflow.get_next_field()["field"]["name"], "email")
        agent = LocalDateOptionAgent()
        first = agent.get_three_options(set(), date(2025, 1, 3))
        second = agent.get_three_options(set(first), date(2025, 1, 3))
        self.assertEqual(len(first + second), 6)
        self.assertFalse(set(first) & set(second))
        self.assertTrue(all(date.fromisoformat(value).weekday() < 5 for value in first + second))


if __name__ == "__main__":
    unittest.main()
