import json
import unittest
import sys
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.report_io import read_json
REPORT = ROOT / "reports" / "background_recall"


@unittest.skipUnless((REPORT / "raw_runs.json.gz").exists() and
                     (ROOT / "data/pilot/customer_index.json").exists() and
                     (ROOT / "data/customer_holdout/customer_index.json").exists() and
                     (ROOT / "data/customer_holdout_4000/customer_index.json").exists(),
                     "Local cohorts and detailed replay traces are not distributed; see README")
class BackgroundReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((REPORT / "benchmark.json").read_text())
        cls.runs = read_json(REPORT / "raw_runs.json.gz")

    def test_all_method_pairs_and_requested_workloads_are_present(self):
        for case in self.report["cases"]:
            for method in ("FIFO", "LRU", "LFU"):
                for suffix in ("", "+AR7", "+AR14"):
                    key = case["name"] + ":" + method + suffix
                    self.assertIn(key, self.report["results"])
                    self.assertEqual(len(self.runs[key]), self.report["repeats"])

    def test_evaluation_customer_cohorts_exclude_training_customers(self):
        training = set(json.loads((ROOT / "data" / "pilot" / "customer_index.json").read_text()))
        for case in self.report["cases"]:
            ids = set(json.loads((ROOT / "data" / case["folder"] / "customer_index.json").read_text()))
            self.assertEqual(len(ids), case["customers"])
            self.assertFalse(ids & training)

    def test_caller_latency_is_measured_trace_time_without_refresh_addition(self):
        for runs in self.runs.values():
            for run in runs:
                trace = run["request_trace"]
                self.assertEqual(run["requests"], len(trace))
                self.assertEqual(run["hits"] + run["misses"], len(trace))
                self.assertEqual(run["foreground_reads"], run["misses"])
                self.assertAlmostEqual(fmean(r["caller_latency_ms"] for r in trace), run["caller"]["mean_ms"])
                for call in trace:
                    self.assertGreaterEqual(call["caller_latency_ms"] + 1e-8, call["service_latency_ms"])
                if run["config"]["recall"]:
                    self.assertGreater(run["background_cpu_ms"], 0)
                    self.assertGreater(run["background_reads"], 0)
                    self.assertGreater(run["swaps"], 0)
                else:
                    self.assertEqual(run["background_cpu_ms"], 0)
                    self.assertEqual(run["background_reads"], 0)
                self.assertLessEqual(run["max_logical_active_staging_slots"], 2 * run["case"]["capacity"])

    def test_actual_concurrency_and_shareable_outputs_exist(self):
        overlap = sum(run["calls_during_build"] for runs in self.runs.values() for run in runs)
        self.assertGreater(overlap, 0)
        for filename in ("grand_comparison.png", "grand_comparison.svg", "grand_comparison.csv", "comparison.html", "benchmark.md"):
            self.assertGreater((REPORT / filename).stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
