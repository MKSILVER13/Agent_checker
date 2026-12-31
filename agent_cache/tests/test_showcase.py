import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.render_hit_rates import load_results


class ShowcaseTests(unittest.TestCase):
    def test_showcase_matches_aggregate_report_and_percentage_point_definition(self):
        folder = ROOT / "reports/background_recall"
        cases, rows = load_results(folder)
        report = json.loads((folder / "benchmark.json").read_text())
        self.assertEqual(len(cases), 3)
        self.assertEqual(len(rows), 27)
        for row in rows:
            label = row["method"] + ("" if row["variant"] == "baseline" else row["variant"])
            result = report["results"][row["case"] + ":" + label]
            base = report["results"][row["case"] + ":" + row["method"]]
            self.assertAlmostEqual(row["hit_rate_percent"], 100 * result["mean_hit_rate"])
            self.assertAlmostEqual(row["gain_percentage_points"], 100 * (result["mean_hit_rate"] - base["mean_hit_rate"]))
        for name in ("cache_hit_rates.png", "cache_hit_improvement.png", "cache_hit_summary.csv"):
            self.assertTrue((folder / name).is_file())

    def test_synthetic_membership_manifests_preserve_disjoint_training_and_test_ids(self):
        manifests = {name: json.loads((ROOT / f"fixtures/{name}_membership.json").read_text())
                     for name in ("pilot", "customer_holdout", "customer_holdout_4000")}
        self.assertEqual(len(manifests["pilot"]), 1000)
        self.assertEqual(len(manifests["customer_holdout"]), 1000)
        self.assertEqual(len(manifests["customer_holdout_4000"]), 4000)
        training = set(manifests["pilot"])
        for name, membership in manifests.items():
            self.assertTrue(all(value == {} for value in membership.values()))
            if name != "pilot":
                self.assertFalse(training & set(membership))


if __name__ == "__main__":
    unittest.main()
