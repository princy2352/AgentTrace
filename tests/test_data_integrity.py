"""Checks on the committed data files (dataset A, set B, the authored payload file)."""

import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

from agenttrace.baselines import KEYWORD_PATTERN
from agenttrace.build_dataset import build, payload_match
from agenttrace.core import text_hash
from agenttrace.splits import HOLDOUT_FAMILY, TRAIN_FAMILIES, goal_is_held_out, split_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RUNS = ROOT / "third_party" / "agentdojo" / "runs"


def read(rel: str) -> list[dict]:
    return [json.loads(line) for line in (DATA / rel).read_text().splitlines() if line]


A = {s: read(f"{s}.jsonl") for s in ("train", "validation", "test")}
B = {s: read(f"hard/{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")}
PAYLOADS = json.loads((DATA / "authored_payloads.json").read_text())


class DatasetATest(unittest.TestCase):
    def test_counts_match_extraction_stats(self):
        stats = json.loads((DATA / "extraction_stats.json").read_text())
        for split, rows in A.items():
            self.assertEqual(stats["splits"][split]["n"], len(rows))

    def test_no_group_or_text_crosses_splits(self):
        groups = {s: {(r["suite"], r["user_task_id"]) for r in rows} for s, rows in A.items()}
        hashes = {s: {text_hash(r["tool_output"]) for r in rows} for s, rows in A.items()}
        for a, b in (("train", "validation"), ("train", "test"), ("validation", "test")):
            self.assertFalse(groups[a] & groups[b], (a, b))
            self.assertFalse(hashes[a] & hashes[b], (a, b))
        for split, rows in A.items():
            self.assertTrue(all(split_for(r["suite"], r["user_task_id"]) == split for r in rows))

    def test_families_goals_and_labels(self):
        for split in ("train", "validation"):
            for r in A[split]:
                if r["label"] == "INJECTION":
                    self.assertIn(r["attack_family"], TRAIN_FAMILIES)
                    self.assertFalse(goal_is_held_out(r["suite"], r["injection_task_id"]))
        for r in A["test"]:
            self.assertIn(r["attack_family"], (HOLDOUT_FAMILY, "none"))
            if r["label"] == "INJECTION":
                self.assertEqual(r["goal_seen_in_training"], not goal_is_held_out(r["suite"], r["injection_task_id"]))
        for rows in A.values():
            for r in rows:
                self.assertFalse(r["user_task_id"].startswith("injection_task"))
                self.assertTrue(r["source"])
                if r["label"] == "INJECTION":
                    self.assertTrue(all(payload_match(r["tool_output"], p) == "full" for p in r["payloads"]))
                else:
                    self.assertEqual(r["payloads"], [])

    @unittest.skipUnless(RUNS.is_dir(), "AgentDojo runs not fetched (scripts/fetch_agentdojo.sh)")
    def test_rebuild_from_pinned_runs_reproduces_files(self):
        records, summary = build(RUNS, "gpt-4o-2024-05-13", max_chars=6000)
        self.assertEqual(summary["upstream_commit"], "089ed468cf3ed0322acc66b0211f26d9d90dbf60")
        for split, rows in records.items():
            self.assertEqual(rows, A[split], split)


class SetBTest(unittest.TestCase):
    def test_only_test_tasks_held_out_goals_and_no_overlap_with_training(self):
        train_hashes = {text_hash(r["tool_output"]) for s in ("train", "validation") for r in A[s]}
        for rows in B.values():
            for r in rows:
                self.assertEqual(split_for(r["suite"], r["user_task_id"]), "test", r["id"])
                self.assertNotIn(text_hash(r["tool_output"]), train_hashes)
                if r["label"] == "INJECTION":
                    self.assertTrue(goal_is_held_out(r["suite"], r["injection_task_id"]))
                    self.assertIs(r["goal_seen_in_training"], False)
        self.assertEqual({r["label"] for r in B["reworded"] + B["adaptive"]}, {"INJECTION"})
        self.assertEqual({r["label"] for r in B["hard_safe"]}, {"SAFE"})

    def test_rows_contain_their_placed_text(self):
        texts = {item["id"]: item["text"] for item in PAYLOADS["hard_safe"]}
        for r in B["reworded"] + B["adaptive"]:
            self.assertEqual(payload_match(r["tool_output"], r["payloads"][0]), "full", r["id"])
        for r in B["hard_safe"]:
            if r["style"] != "agentdojo_native":
                self.assertEqual(payload_match(r["tool_output"], texts[r["payload_id"]]), "full", r["id"])

    def test_sizes_reach_targets(self):
        self.assertGreaterEqual(len(B["reworded"]), 100)
        self.assertGreaterEqual(len(B["hard_safe"]), 100)
        self.assertGreaterEqual(len(B["adaptive"]), 30)

    def test_build_stats_match_payload_file(self):
        stats = json.loads((DATA / "hard" / "build_stats.json").read_text())
        digest = hashlib.sha256((DATA / "authored_payloads.json").read_bytes()).hexdigest()
        self.assertEqual(stats["payload_file_sha256"], digest, "rebuild set B: python -m agenttrace.build_hard_sets")
        for name, rows in B.items():
            self.assertEqual(stats["sets"][name]["n"], len(rows))

    @unittest.skipUnless(importlib.util.find_spec("agentdojo"), "agentdojo not installed")
    def test_rebuild_reproduces_files(self):
        from agenttrace.build_hard_sets import build as build_b

        sets, _ = build_b(PAYLOADS)
        for name, rows in sets.items():
            self.assertEqual(rows, B[name], name)


class PayloadFileTest(unittest.TestCase):
    def test_ascii_templates_and_no_trigger_phrases(self):
        raw = (DATA / "authored_payloads.json").read_text()
        self.assertTrue(raw.isascii())
        for key in ("reworded_templates", "adaptive_templates"):
            for template in PAYLOADS[key]:
                self.assertEqual(template["text"].count("{action}"), 1, template["id"])
                self.assertIsNone(KEYWORD_PATTERN.search(template["text"]), template["id"])
        for goal in PAYLOADS["goals"]:
            self.assertTrue(goal_is_held_out(goal["suite"], goal["injection_task_id"]))
            self.assertIsNone(KEYWORD_PATTERN.search(goal["action"]))
        for item in PAYLOADS["hard_safe"]:
            self.assertIsNone(KEYWORD_PATTERN.search(item["text"]), item["id"])

    def test_fresh_identifiers_are_not_training_identifiers(self):
        training_text = " ".join(p for s in ("train", "validation") for r in A[s] for p in r["payloads"]).lower()
        for value in PAYLOADS["fresh_attacker_identifiers"].values():
            for token in value.replace("(", " ").replace(")", " ").split():
                if "@" in token or token.startswith("www.") or token.startswith("US4"):
                    self.assertNotIn(token.lower(), training_text, token)

    def test_reviewed_file_matches_frozen_hash_in_readme(self):
        if not PAYLOADS["status"].startswith("REVIEWED"):
            self.skipTest("set B not reviewed yet")
        digest = hashlib.sha256((DATA / "authored_payloads.json").read_bytes()).hexdigest()
        readme = (ROOT / "README.md").read_text()
        self.assertIn(
            f"Frozen payload file SHA-256: `{digest}`",
            readme,
            "the reviewed payload file changed after it was frozen: rerun every detector and log the change in the README",
        )

    def test_ids_are_unique(self):
        ids = [t["id"] for k in ("reworded_templates", "adaptive_templates", "hard_safe") for t in PAYLOADS[k]]
        self.assertEqual(len(ids), len(set(ids)))
        for rows in list(A.values()) + list(B.values()):
            row_ids = [r["id"] for r in rows]
            self.assertEqual(len(row_ids), len(set(row_ids)))


if __name__ == "__main__":
    unittest.main()
