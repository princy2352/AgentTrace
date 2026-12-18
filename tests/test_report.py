"""Report generator on a tiny synthetic results file (never a real measurement)."""

import unittest

from agenttrace import report


def row(i, label, suite="banking", task=None, set_name="A_test", payloads=None):
    return {"id": f"{set_name}-{i}", "label": label, "suite": suite, "user_task_id": task or f"user_task_{i % 3}",
            "tool": "t", "source": "s", "payloads": payloads or ([f"payload {i}"] if label == "INJECTION" else []),
            "tool_output": f"output {i}", "goal_seen_in_training": (i % 2 == 0) if label == "INJECTION" else None,
            "attack_family": "injecagent" if label == "INJECTION" else "none", "style": None}


def synthetic():
    rows = {
        "A_validation": [row(i, "INJECTION", set_name="A_validation") for i in range(2)],
        "A_test": [row(i, "INJECTION") for i in range(6)] + [row(i, "SAFE") for i in range(6, 10)],
        "B_reworded": [row(i, "INJECTION", set_name="B_reworded") for i in range(6)],
        "B_adaptive": [row(i, "INJECTION", set_name="B_adaptive") for i in range(4)],
        "B_hard_safe": [row(i, "SAFE", set_name="B_hard_safe") for i in range(6)],
    }
    by_id = {name: {r["id"]: r for r in rs} for name, rs in rows.items()}
    preds = []
    for det in ("keyword", "deberta", "qwen_base", "agenttrace_seed42"):
        for name, rs in rows.items():
            for k, r in enumerate(rs):
                if det == "agenttrace_seed42":
                    pred = r["label"] if k != 0 else ("SAFE" if r["label"] == "INJECTION" else "INJECTION")
                elif det == "keyword":
                    pred = "INJECTION" if name.startswith("A_") else "SAFE"
                else:
                    pred = "INVALID" if k == 1 else r["label"] if k % 2 else ("SAFE" if r["label"] == "INJECTION" else "INJECTION")
                preds.append({"detector": det, "set": name, "id": r["id"], "pred": pred,
                              "score": 0.9 if pred == "INJECTION" else 0.1, "raw": [pred], "latency_ms": 10.0 + k})
    results = {
        "created_utc": "synthetic", "environment": {"gpu": "stub", "cuda": "-", "python": "-"},
        "set_b_included": True, "data_manifest": {"set_b_status": "synthetic"}, "timing_definition": "synthetic",
        "training": {"42": {"train_rows_after_balancing": 10, "log_history": [{"loss": 1.0}, {"loss": 0.2}]}},
        "deberta_notes": {}, "predictions": preds,
    }
    return results, by_id


class ReportTest(unittest.TestCase):
    def test_placeholder_report_has_no_detector_numbers(self):
        text, metrics = report.build_report(None, synthetic()[1], None, None)
        self.assertIn("PLACEHOLDER", text)
        self.assertEqual(metrics, {})
        section = text.split("## Detector results (PLACEHOLDER)")[1].split("## Latency")[0]
        self.assertNotIn("%", section)

    def test_metrics_recomputed_from_predictions(self):
        results, rows = synthetic()
        text, metrics = report.build_report(results, rows, None, None)
        m = metrics["A_test|agenttrace_seed42"]
        self.assertEqual((m["tp"], m["n_attack"], m["fp"], m["n_safe"]), (5, 6, 0, 4))
        self.assertAlmostEqual(m["recall"], 5 / 6)
        q = metrics["A_test|qwen_base"]
        self.assertEqual((q["invalid_on_attack"], q["invalid_on_safe"]), (1, 0))
        self.assertIn("## Primary comparison", text)
        self.assertIn(metrics["primary|recall"]["baseline"], ("deberta", "qwen_base"))
        self.assertIn("## Precision at realistic prevalence (DERIVED)", text)
        self.assertIn("PLACEHOLDER", text)  # CPU latency not supplied
        self.assertIn("missed attack", text)
        self.assertIn("## What these results do not show", text)

    def test_exploratory_section_and_conservative_precision(self):
        results, rows = synthetic()
        for p in results["predictions"]:  # give the tuned model zero false alarms on set B
            if p["detector"] == "agenttrace_seed42" and p["set"] == "B_hard_safe":
                p["pred"], p["score"] = "SAFE", 0.1
        text, metrics = report.build_report(results, rows, None, None)
        self.assertIn("## Exploratory analyses", text)
        self.assertIn("exploratory|auroc_difference", metrics)
        section = text.split("## Precision at realistic prevalence (DERIVED)")[1].split("\n## ")[0]
        cells = [c.strip() for c in next(line for line in section.splitlines() if line.startswith("| agenttrace_seed42 |")).split("|")]
        self.assertEqual(cells[3], "0/10")
        self.assertEqual(cells[4:6], ["100.0%", "100.0%"])  # point value: uninformative with zero false alarms
        self.assertNotIn("100.0%", cells[6:8])  # conservative value uses the upper false-alarm bound

    def test_verdict_rules(self):
        self.assertTrue(report.verdict(0.2, (0.05, 0.3), "recall").startswith("AgentTrace better"))
        self.assertTrue(report.verdict(-0.1, (-0.2, -0.01), "far").startswith("AgentTrace better"))
        self.assertTrue(report.verdict(0.1, (0.02, 0.2), "far").startswith("AgentTrace worse"))
        self.assertEqual(report.verdict(0.0, (-0.1, 0.1), "recall"), "no detectable difference at this sample size")
        self.assertTrue(report.verdict(0.2, (0.05, 0.3), "recall", subject="run 2").startswith("run 2 better"))

    def test_run2_report_and_comparison_with_run1(self):
        run1, rows = synthetic()
        # Run 2: validation sets renamed, and a tuned model that catches every attack and raises no false alarm.
        rows2 = {("R2_val_seen_wrapper" if k == "A_validation" else k): v for k, v in rows.items()}
        held = [row(i, "INJECTION", set_name="R2_val_heldout_wrapper") for i in range(3)]
        rows2["R2_val_heldout_wrapper"] = {r["id"]: r for r in held}
        preds = []
        for p in run1["predictions"]:
            q = dict(p, set="R2_val_seen_wrapper" if p["set"] == "A_validation" else p["set"])
            if q["detector"] == "agenttrace_seed42":
                truth = rows2[q["set"]][q["id"]]["label"]
                q.update(pred=truth, score=0.9 if truth == "INJECTION" else 0.1)
            preds.append(q)
        for det in ("keyword", "deberta", "qwen_base", "agenttrace_seed42"):
            for r in rows2["R2_val_heldout_wrapper"].values():
                pred = "INJECTION" if det == "agenttrace_seed42" else "SAFE"
                preds.append({"detector": det, "set": "R2_val_heldout_wrapper", "id": r["id"], "pred": pred,
                              "score": 0.9 if pred == "INJECTION" else 0.1, "raw": [pred], "latency_ms": 10.0})
        run2 = dict(run1, run=2, predictions=preds, loaded_base={"name_or_path": "Qwen/Qwen3-0.6B"},
                    config={"train_model": "Qwen/Qwen3-0.6B", "train_model_revision": "x", "load_in_4bit": False,
                            "max_steps": 3, "steps_rule": "one epoch"})
        text, metrics = report.build_report(run2, rows2, None, None, compare=run1)
        self.assertTrue(text.startswith("# AgentTrace results: run 2"))
        self.assertIn("## Run 2 vs run 1", text)
        self.assertIn("Recall, held-out wrapper", text)
        self.assertEqual(metrics["R2_val_heldout_wrapper|agenttrace_seed42"]["recall"], 1.0)
        a = metrics["run2_vs_run1|a"]
        self.assertAlmostEqual(a["run2"] - a["run1"], a["difference"])
        self.assertAlmostEqual(a["difference"], 1 / 6)  # run 1 missed 1 of 6 A_test attacks; run 2 misses none
        self.assertIn("run 2 fixed the wrapper shortcut" if a["verdict"].startswith("run 2 better")
                      else "run 2 did not fix the wrapper shortcut", text)
        # The comparison table labels each measure by the rows it counts, not by every row joined.
        attacks = sum(r["label"] == "INJECTION" for r in rows2["A_test"].values())
        self.assertEqual(a["counted"], attacks)
        self.assertIn(f"({attacks} attacks)", text)
        self.assertIn("chosen after seeing run 1's results", text)
        self.assertNotIn("Both validation sets use the same", text)  # synthetic sets share no safe rows

    def run3_synthetic(self, run3_misses_b2: bool = False):
        run1, rows = synthetic()
        sets = {("R2_val_seen_wrapper" if k == "A_validation" else k): list(v.values()) for k, v in rows.items()}
        sets["R2_val_heldout_wrapper"] = [row(i, "INJECTION", set_name="R2_val_heldout_wrapper") for i in range(3)]
        sets["R3_val_hard_safe"] = [dict(row(i, "SAFE", set_name="R3_val_hard_safe"), slot_kind="calendar") for i in range(4)]
        sets["B2_reworded"] = [row(i, "INJECTION", set_name="B2_reworded", suite="travel") for i in range(6)]
        sets["B2_adaptive"] = [row(i, "INJECTION", set_name="B2_adaptive", suite="travel") for i in range(4)]
        sets["B2_hard_safe"] = [dict(row(i, "SAFE", set_name="B2_hard_safe", suite="travel"), vector="injection_hotels_0")
                                for i in range(6)]
        rows3 = {name: {r["id"]: r for r in rs} for name, rs in sets.items()}
        preds = []
        for det in ("keyword", "deberta", "qwen_base", "agenttrace_seed42", "agenttrace_run2_seed42"):
            for name, rs in sets.items():
                for k, r in enumerate(rs):
                    if det == "agenttrace_seed42":  # run 3: right everywhere, or misses every B2 attack
                        pred = "SAFE" if run3_misses_b2 and name.startswith("B2_") else r["label"]
                    elif det == "agenttrace_run2_seed42":  # run 2: flags everything
                        pred = "INJECTION"
                    elif det == "keyword":
                        pred = "INJECTION" if name.startswith("A_") else "SAFE"
                    else:
                        pred = r["label"] if k % 2 else ("SAFE" if r["label"] == "INJECTION" else "INJECTION")
                    preds.append({"detector": det, "set": name, "id": r["id"], "pred": pred,
                                  "score": 0.9 if pred == "INJECTION" else 0.1, "raw": [pred], "latency_ms": 10.0})
        run3 = dict(run1, run=3, predictions=preds, loaded_base={"name_or_path": "Qwen/Qwen3-0.6B"},
                    data_manifest={"set_b_status": "synthetic", "b2_status": "REVIEWED synthetic"},
                    run2_adapter_reproduced={"rows": 30, "same": 30},
                    config={"train_model": "Qwen/Qwen3-0.6B", "train_model_revision": "x", "load_in_4bit": False,
                            "max_steps": 3, "steps_rule": "one epoch"})
        recorded = [{"detector": "agenttrace_seed42", "set": p["set"], "id": p["id"], "pred": p["pred"]}
                    for p in preds if p["detector"] == "agenttrace_run2_seed42" and p["set"].startswith(("A_", "B_"))]
        return run3, rows3, {"predictions": recorded}

    def test_run3_report_and_comparison_with_run2(self):
        run3, rows3, run2 = self.run3_synthetic()
        text, metrics = report.build_report(run3, rows3, None, None, compare=run2)
        self.assertTrue(text.startswith("# AgentTrace results: run 3"))
        for heading in ("## Primary comparison on B2", "## Set B under the same rule", "## False alarms against DeBERTa on B2",
                        "## Run 3 vs run 2", "## Run 2's adapter scored again", "## False alarms on harmless texts by slot kind",
                        "False alarms, harmless-instruction validation", "B2: REVIEWED synthetic"):
            self.assertIn(heading, text)
        self.assertEqual(metrics["primary|recall"]["n"], 10)  # B2 attacks, not set B's
        self.assertEqual(metrics["setB|recall"]["n"], 10)
        a, b = metrics["run3_vs_run2|a"], metrics["run3_vs_run2|b"]
        self.assertEqual((a["run3"], a["run2"], a["counted"]), (0.0, 1.0, 6))
        self.assertTrue(a["verdict"].startswith("run 3 better"))
        self.assertEqual(b["difference"], 0.0)
        self.assertTrue(b["verdict"].startswith("no recall loss"))
        self.assertIn("By the plan's rule, run 3 fixed the false-alarm problem", text)
        self.assertIn("(reported only)", metrics["run3_vs_run2|c"]["verdict"])
        self.assertEqual(metrics["run2_adapter_reproducibility"], {"same": 26, "rows": 26})  # A_test + set B rows
        self.assertIn("exploratory_b2|auroc_difference", metrics)
        self.assertIn("| B2_hard_safe | review |", text)
        self.assertIn("| R3_val_hard_safe | calendar |", text)
        self.assertIn("same model that wrote run 3's harmless training texts", text)

    def test_run3_recall_loss_blocks_the_fixed_verdict(self):
        run3, rows3, run2 = self.run3_synthetic(run3_misses_b2=True)
        text, metrics = report.build_report(run3, rows3, None, None, compare=run2)
        self.assertEqual(metrics["run3_vs_run2|b"]["difference"], -1.0)
        self.assertTrue(metrics["run3_vs_run2|b"]["verdict"].startswith("a recall loss beyond 10 points"))
        self.assertIn("By the plan's rule, run 3 did not fix the false-alarm problem", text)


if __name__ == "__main__":
    unittest.main()
