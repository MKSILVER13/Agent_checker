import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.report_io import read_json, write_json


class ReportIOTests(unittest.TestCase):
    def test_compressed_and_plain_reports_are_readable_with_legacy_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = {"caller_latency_ms": [0.123, 1.234], "missing": None, "name": "customer"}
            write_json(root / "raw.json.gz", data)
            self.assertEqual(read_json(root / "raw.json.gz"), data)
            self.assertEqual(read_json(root / "raw.json"), data)
            write_json(root / "plain.json", data)
            self.assertEqual(read_json(root / "plain.json.gz"), data)
            self.assertFalse(list(root.glob("*.tmp")))

    def test_failed_report_write_preserves_previous_report(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "raw.json.gz"
            write_json(target, {"valid": True})
            with self.assertRaises(ValueError):
                write_json(target, {"invalid": math.nan})
            self.assertEqual(read_json(target), {"valid": True})
            self.assertFalse(list(target.parent.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
