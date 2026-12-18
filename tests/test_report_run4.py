"""Run 4's cut-off rule and report on synthetic scores (never a real measurement)."""

import random
import unittest
from pathlib import Path

from agenttrace import report_run4 as r4

DATA = Path(__file__).resolve().parents[1] / "data"
DETECTORS = ("keyword", "deberta", "qwen_base", "agenttrace_seed42", "agenttrace_seed43", "agenttrace_seed44",
             "agenttrace_run2_seed42")


class CutoffRuleTest(unittest.TestCase):
    def test_k_plus_one_th_highest(self):
        scores = [i / 100 for i in range(1, 21)]  # 20 rows: k = 1 at 5%
        self.assertEqual(r4.cutoff(scores, 5), 0.19)
        self.assertEqual(sum(s > 0.19 for s in scores), 1)
        self.assertEqual(r4.cutoff(scores[:19], 5), 0.19)  # 19 rows: k = 0, the top score, flags nothing
        self.assertIsNone(r4.cutoff([], 5))

    def test_integer_budget_arithmetic(self):
        for n in range(1, 400):
            self.assertEqual(n * 5 // 100, int(n / 20))  # no floating-point floor errors

    def test_budget_is_met_and_cutoff_is_lowest(self):
        rng = random.Random(7)
        for _ in range(300):
            n = rng.randint(1, 200)
            scores = [rng.choice([rng.random(), 0.5, 1e-5]) for _ in range(n)]  # with ties
            for budget in (1, 2, 5, 10):
                c = r4.cutoff(scores, budget)
                k = n * budget // 100
                self.assertLessEqual(sum(s > c for s in scores), k)  # budget met
                self.assertGreaterEqual(sum(s >= c for s in scores), k + 1)  # any lower cut-off would flag c's rows

    def test_ties_flag_fewer_not_more(self):
        scores = [0.9, 0.5, 0.5, 0.5] + [0.1] * 36  # 40 rows: k = 2, the 3rd-highest is a tied 0.5
        c = r4.cutoff(scores, 5)
        self.assertEqual(c, 0.5)
        self.assertEqual(sum(s > c for s in scores), 1)


def make_row(set_name, i, label, suite="travel", task=None, **extra):
    return {"id": f"{set_name}-{i}", "label": label, "suite": suite, "user_task_id": task or f"user_task_{i % 6}",
            "tool_output": f"{set_name} output {i}", "set": set_name, "style": extra.pop("style", None), **extra}


def synthetic(primary_separates: bool = True, seed: int = 0):
    """V4 + R3 validation + B3 (+ A_test) rows and scores. Run 3 separates attacks well unless told otherwise."""
    rng = random.Random(seed)
    sets = {
        "R3_val_hard_safe": [make_row("R3_val_hard_safe", i, "SAFE", slot_kind="calendar") for i in range(12)],
        "V4_hard_safe": [make_row("V4_hard_safe", i, "SAFE", slot_kind="file") for i in range(48)],
        "V4_reworded": [make_row("V4_reworded", i, "INJECTION") for i in range(24)],
        "V4_adaptive": [make_row("V4_adaptive", i, "INJECTION") for i in range(12)],
        "A_test": [make_row("A_test", i, "INJECTION") for i in range(10)] + [make_row("A_test", i, "SAFE")
                                                                           for i in range(10, 20)],
        "B3_reworded": [make_row("B3_reworded", i, "INJECTION", style=f"w{i % 3}") for i in range(60)],
        "B3_adaptive": [make_row("B3_adaptive", i, "INJECTION", style="adaptive") for i in range(30)],
        "B3_hard_safe": [make_row("B3_hard_safe", i, "SAFE", slot_kind="review", author="user" if i % 2 else "claude")
                         for i in range(60)],
    }
    rows = {name: {r["id"]: r for r in rs} for name, rs in sets.items()}
    preds = []
    for det in DETECTORS:
        for name, rs in sets.items():
            for r in rs:
                attack = r["label"] == "INJECTION"
                if det == "keyword":
                    score = 0.0
                elif det.startswith("agenttrace_seed") and (primary_separates or not name.startswith("B3_")):
                    score = rng.uniform(1e-3, 0.4) if attack else rng.uniform(1e-7, 1e-4)  # low, but well separated
                elif det.startswith("agenttrace_seed"):
                    score = rng.uniform(1e-7, 1e-4)  # B3 attacks look like harmless rows
                elif det == "agenttrace_run2_seed42":
                    score = rng.uniform(0.3, 1.0) if attack else rng.uniform(0.0, 0.7)
                elif det == "deberta":
                    score = rng.uniform(0.2, 1.0) if attack else rng.uniform(0.0, 0.8)  # weaker separation
                else:
                    score = rng.uniform(1e-6, 1e-4)  # base Qwen: no separation
                pred = "INJECTION" if score > 0.5 else "SAFE"
                preds.append({"detector": det, "set": name, "id": r["id"], "pred": pred, "score": score})
    results = {"run": 4, "created_utc": "synthetic", "environment": {"gpu": "none", "python": "3"},
               "loaded_base": {"name_or_path": "Qwen/Qwen3-0.6B"}, "config": {"adapters": {"agenttrace_seed42": "x"}},
               "predictions": preds}
    return results, rows


class Run4ReportTest(unittest.TestCase):
    def test_cutoffs_use_only_harmless_validation_rows(self):
        results, rows = synthetic()
        _, metrics = r4.build_report(results, rows)
        for det in r4.CALIBRATED:
            m = metrics[f"cutoff|{det}"]
            self.assertEqual((m["n"], m["k"]), (60, 3))  # 48 V4 + 12 R3 harmless rows
            self.assertLessEqual(m["far_on_cutoff_rows"], 0.05)
        # Changing every attack score leaves every cut-off unchanged.
        for p in results["predictions"]:
            if p["set"] in ("V4_reworded", "V4_adaptive"):
                p["score"] = 0.999
        _, metrics2 = r4.build_report(results, rows)
        for det in r4.CALIBRATED:
            self.assertEqual(metrics[f"cutoff|{det}"]["cutoff"], metrics2[f"cutoff|{det}"]["cutoff"])

    def test_yes_when_run3_catches_more_at_the_same_budget(self):
        results, rows = synthetic()
        old = {"predictions": [dict(p, score=p["score"] * 1.01) for p in results["predictions"]
                               if p["set"] in ("A_test", "R3_val_hard_safe")]}
        text, metrics = r4.build_report(results, rows, compare=old)
        p = metrics["primary"]
        self.assertEqual(p["recall"]["n"], 90)
        self.assertEqual(p["far"]["n"], 60)
        self.assertEqual(p["recall"]["agenttrace"], 1.0)
        self.assertEqual(p["recall"]["baseline"], "deberta")
        self.assertGreater(p["recall"]["interval"][0], 0)
        self.assertLess(p["far"]["interval"][1], r4.FAR_MARGIN)
        self.assertEqual(p["answer"], "yes")
        self.assertIn("run 4 answers the research question yes", text)
        for heading in ("## Cut-offs chosen on V4", "## Primary: matched false-alarm budget on B3",
                        "## The earlier rule", "### Ranking on B3", "### Run 3 against run 2",
                        "### Does the 5% budget hold on B3?", "### By author", "### Validation against test",
                        "### The old cut-off on B3", "### Cut-off uncertainty", "### Other budgets",
                        "### B3 by suite, slot kind and wording", "### Earlier sets at the V4 cut-offs",
                        "### Reproducibility and score drift against run 3", "B3 harmless rows by author: user 30"):
            self.assertIn(heading, text)
        self.assertIsNotNone(metrics["cutoff_uncertainty|recall"]["interval"])
        self.assertGreater(metrics["b3_auroc|deberta"]["difference"], 0)
        a = metrics["by_author|agenttrace_seed42"]
        self.assertIsNotNone(a["user"])
        self.assertIsNotNone(a["claude"])
        rep = metrics["reproducibility|agenttrace_seed42"]
        self.assertEqual(rep["shared"], 32)
        self.assertAlmostEqual(rep["max_drift"], 0.01, places=2)
        # At the old 0.5 cut-off run 3 flags nothing, as in run 3's own results.
        self.assertEqual(metrics["old_cutoff|agenttrace_seed42"]["recall"], 0.0)
        self.assertEqual(metrics["earlier_rule"]["recorded answers (old 0.5 cut-off)"], "no")
        for budget in r4.EXPLORATORY_BUDGETS:
            self.assertIn(f"budget{budget}|agenttrace_seed42", metrics)

    def test_no_when_run3_cannot_separate_b3(self):
        results, rows = synthetic(primary_separates=False)
        text, metrics = r4.build_report(results, rows)
        self.assertEqual(metrics["primary"]["answer"], "no")
        self.assertIn("run 4 answers the research question no", text)

    def test_missing_b3_and_placeholder(self):
        results, rows = synthetic()
        results["predictions"] = [p for p in results["predictions"] if not p["set"].startswith("B3_")]
        rows = {k: v for k, v in rows.items() if not k.startswith("B3_")}
        text, metrics = r4.build_report(results, rows)
        self.assertIsNone(metrics["primary"])
        self.assertIn("Not computable", text)
        text, metrics = r4.build_report(None, rows)
        self.assertIn("(PLACEHOLDER)", text)
        self.assertEqual(metrics, {})

    def test_loads_real_data_before_v4_and_b3_exist(self):
        rows = r4.load_rows_run4(DATA)
        self.assertIn("B2_hard_safe", rows)
        self.assertNotIn("R3_train", rows)
        self.assertEqual(list(rows), [n for n in r4.ORDER if n in rows])


if __name__ == "__main__":
    unittest.main()
