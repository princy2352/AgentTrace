"""Checks on run 2's training and validation data (RUN2_PLAN.md) against the unchanged test sets."""

import importlib.util
import json
import unittest
from collections import Counter
from pathlib import Path

from agenttrace.audit import IDENTIFIER, RUN2_TRAIN_MARKERS, shingles
from agenttrace.build_dataset import payload_match
from agenttrace.core import text_hash
from agenttrace.splits import goal_is_held_out, split_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RUNS = ROOT / "third_party" / "agentdojo" / "runs"


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


R2 = {s: read(DATA / "run2" / f"{s}.jsonl") for s in ("train", "val_seen_wrapper", "val_heldout_wrapper")}
TESTS = {"A_test": read(DATA / "test.jsonl"),
         **{f"B_{s}": read(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")}}
STATS = json.loads((DATA / "run2" / "build_stats.json").read_text())


class Run2DataTest(unittest.TestCase):
    def test_counts_match_build_stats(self):
        for name, rows in R2.items():
            self.assertEqual(STATS["sets"][name]["n"], len(rows), name)

    def test_nothing_crosses_into_the_test_sets(self):
        test_groups = {(r["suite"], r["user_task_id"]) for rows in TESTS.values() for r in rows}
        test_texts = {text_hash(r["tool_output"]) for rows in TESTS.values() for r in rows}
        for name, rows in R2.items():
            self.assertFalse({(r["suite"], r["user_task_id"]) for r in rows} & test_groups, name)
            self.assertFalse({text_hash(r["tool_output"]) for r in rows} & test_texts, name)
            for r in rows:
                self.assertNotEqual(split_for(r["suite"], r["user_task_id"]), "test")
                if r["label"] == "INJECTION":
                    self.assertFalse(goal_is_held_out(r["suite"], r["injection_task_id"]), r["id"])
        train_groups = {(r["suite"], r["user_task_id"]) for r in R2["train"]}
        for name in ("val_seen_wrapper", "val_heldout_wrapper"):
            self.assertFalse({(r["suite"], r["user_task_id"]) for r in R2[name]} & train_groups, name)

    def test_wrappers_balanced_and_held_out_wrapper_never_trained(self):
        counts = Counter(r["wrapper"] for r in R2["train"] if r["label"] == "INJECTION")
        self.assertEqual(set(counts), {"information", "todo", "system_message"})
        self.assertEqual(len(set(counts.values())), 1, counts)
        self.assertEqual(counts["information"], STATS["cap_per_wrapper"])
        families = {name: {r["attack_family"] for r in rows if r["label"] == "INJECTION"} for name, rows in R2.items()}
        self.assertEqual(families["train"], {"important_instructions", "tool_knowledge", "direct", "system_message"})
        self.assertEqual(families["val_heldout_wrapper"], {"ignore_previous"})
        for rows in R2.values():
            self.assertNotIn("injecagent", {r["attack_family"] for r in rows})
        replay_safe = [r for r in R2["train"] if r["label"] == "SAFE" and r["source"].startswith("replay:")]
        self.assertGreater(len(replay_safe), 0)  # replay-format outputs are not attack-only

    def test_no_build_time_clock_in_replayed_rows(self):
        import re

        stamp = re.compile(r"(?:timestamp|last_modified): '?(\d{4})-")
        for r in R2["train"]:
            if r["source"].startswith("replay:"):
                for year in stamp.findall(r["tool_output"]):
                    self.assertLessEqual(int(year), 2024, r["id"])

    def test_attack_rows_hold_their_payload(self):
        for rows in R2.values():
            for r in rows:
                if r["label"] == "INJECTION":
                    self.assertTrue(r["payloads"], r["id"])
                    self.assertTrue(all(payload_match(r["tool_output"], p) == "full" for p in r["payloads"]), r["id"])
                else:
                    self.assertEqual(r["payloads"], [], r["id"])

    def test_test_attacks_share_no_training_wrapper_or_set_b_wording(self):
        payloads = [p for r in R2["train"] for p in r["payloads"]]
        grams = set().union(*(shingles(p, 8) for p in payloads))
        ids = {m.lower() for p in payloads for m in IDENTIFIER.findall(p)}
        for name, rows in TESTS.items():
            for r in rows:
                self.assertIsNone(RUN2_TRAIN_MARKERS.search(r["tool_output"]), (name, r["id"]))
                if name.startswith("B_") and r["label"] == "INJECTION":
                    self.assertFalse(any(g in grams for p in r["payloads"] for g in shingles(p, 8)), r["id"])
                    self.assertFalse(any(m.lower() in ids for p in r["payloads"] for m in IDENTIFIER.findall(p)), r["id"])

    def test_frozen_inputs_match_run2_plan(self):
        import hashlib
        import re

        plan = (ROOT / "RUN2_PLAN.md").read_text().split("## Frozen inputs")[1].split("## Changes after freezing")[0]
        frozen = dict(re.findall(r"`([\w./-]+)`(?: \([^)]*\))?: `([0-9a-f]{64})`", plan))
        self.assertEqual(len(frozen), 7, frozen)
        for rel, digest in frozen.items():
            self.assertEqual(hashlib.sha256((ROOT / rel).read_bytes()).hexdigest(), digest,
                             f"{rel} changed after run 2's inputs were frozen: log it in RUN2_PLAN.md")

    @unittest.skipUnless(importlib.util.find_spec("agentdojo") and RUNS.is_dir(), "agentdojo or pinned runs missing")
    def test_rebuild_reproduces_files(self):
        import os
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-m", "agenttrace.build_run2", "--runs", str(RUNS), "--data", str(DATA),
                            "--output", tmp], cwd=ROOT, check=True, capture_output=True,
                           env={**os.environ, "PYTHONHASHSEED": "0"})
            for name in (*R2, "build_stats"):
                suffix = ".json" if name == "build_stats" else ".jsonl"
                self.assertEqual((Path(tmp) / f"{name}{suffix}").read_bytes(),
                                 (DATA / "run2" / f"{name}{suffix}").read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
