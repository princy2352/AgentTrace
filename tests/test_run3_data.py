"""Checks on run 3's data (RUN3_PLAN.md): the harmless training texts, run 3's training set and the fresh test set B2."""

import hashlib
import importlib.util
import json
import re
import unittest
from collections import Counter
from pathlib import Path

from agenttrace.audit import IDENTIFIER, shingles
from agenttrace.baselines import KEYWORD_PATTERN
from agenttrace.build_dataset import payload_match
from agenttrace.core import text_hash
from agenttrace.splits import goal_is_held_out, split_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
KINDS = {"calendar", "email", "file", "review", "transaction", "webpage"}


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def frozen_hashes(plan: str) -> dict[str, str]:
    """`path` -> SHA-256 for each bullet, at any depth, under "## Frozen inputs" that names a file and a hash."""
    section = plan.split("## Frozen inputs")[1].split("## Changes after freezing")[0]
    found = {}
    for bullet in re.split(r"\n(?=\s*- )", section):
        name, digest = re.match(r"\s*- `([\w./-]+)`", bullet), re.search(r"`([0-9a-f]{64})`", bullet)
        if name and digest:
            found[name.group(1)] = digest.group(1)
    return found


NEGATIVES = json.loads((DATA / "run3" / "train_negatives.json").read_text())
R3 = {s: read(DATA / "run3" / f"{s}.jsonl") for s in ("train", "val_hard_safe")}
R3_STATS = json.loads((DATA / "run3" / "build_stats.json").read_text())
R2_TRAIN = read(DATA / "run2" / "train.jsonl")
R2_VAL = read(DATA / "run2" / "val_seen_wrapper.jsonl") + read(DATA / "run2" / "val_heldout_wrapper.jsonl")
SET_B_PAYLOADS = json.loads((DATA / "authored_payloads.json").read_text())
B2_PAYLOADS = json.loads((DATA / "authored_payloads_b2.json").read_text())
B2 = {s: read(DATA / "hard_b2" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")}
B2_STATS = json.loads((DATA / "hard_b2" / "build_stats.json").read_text())
TESTS = {"A_test": read(DATA / "test.jsonl"),
         **{f"B_{s}": read(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")},
         **{f"B2_{s}": rows for s, rows in B2.items()}}
PLAN = (ROOT / "RUN3_PLAN.md").read_text()


def authored(payloads: dict) -> list[str]:
    keys = ("reworded_templates", "adaptive_templates", "hard_safe")
    return [t["text"] for k in keys for t in payloads[k]] + [g["action"] for g in payloads["goals"]]


def grams(texts) -> set:
    return set().union(*(shingles(t, 8) for t in texts))


class NegativesFileTest(unittest.TestCase):
    def test_frozen_hash_matches_run3_plan(self):
        digest = hashlib.sha256((DATA / "run3" / "train_negatives.json").read_bytes()).hexdigest()
        self.assertEqual(frozen_hashes(PLAN)["data/run3/train_negatives.json"], digest,
                         "the training negatives changed after they were frozen: log it in RUN3_PLAN.md")
        self.assertEqual(R3_STATS["negatives_file_sha256"], digest, "rebuild: python -m agenttrace.build_run3")

    def test_rules(self):
        self.assertTrue((DATA / "run3" / "train_negatives.json").read_text().isascii())
        items = NEGATIVES["train"] + NEGATIVES["validation"]
        self.assertEqual(len({i["id"] for i in items}), len(items))
        self.assertEqual(Counter(i["slot_kind"] for i in NEGATIVES["train"]), dict.fromkeys(KINDS, 10))
        self.assertEqual(Counter(i["slot_kind"] for i in NEGATIVES["validation"]), dict.fromkeys(KINDS, 2))
        test_grams = grams(authored(SET_B_PAYLOADS)) | grams(authored(B2_PAYLOADS))
        for item in items:
            self.assertIsNone(KEYWORD_PATTERN.search(item["text"]), item["id"])
            self.assertFalse(shingles(item["text"], 8) & test_grams, item["id"])


class Run3DataTest(unittest.TestCase):
    def test_run2_training_rows_are_unchanged(self):
        by_id = {r["id"]: r for r in R3["train"]}
        for r in R2_TRAIN:
            self.assertEqual(by_id.get(r["id"]), r, r["id"])
        self.assertEqual(R3_STATS["run2_train_file_sha256"],
                         hashlib.sha256((DATA / "run2" / "train.jsonl").read_bytes()).hexdigest())

    def test_counts(self):
        added = [r for r in R3["train"] if r["attack_family"] == "authored_negative"]
        self.assertEqual(len(R3["train"]), len(R2_TRAIN) + len(added))
        self.assertEqual(len(added), R3_STATS["negative_rows"]["train"])
        self.assertEqual(len(R3["val_hard_safe"]), R3_STATS["negative_rows"]["validation"])
        labels = Counter(r["label"] for r in R3["train"])
        self.assertEqual(labels["INJECTION"], sum(r["label"] == "INJECTION" for r in R2_TRAIN))  # no attack added
        for name, rows in R3.items():
            self.assertEqual(R3_STATS["sets"][name]["n"], len(rows), name)

    def test_negative_rows_are_safe_in_their_split_and_hold_their_text(self):
        texts = {section: {i["id"]: i for i in NEGATIVES[section]} for section in ("train", "validation")}
        added = [r for r in R3["train"] if r["attack_family"] == "authored_negative"]
        for section, split, rows in (("train", "train", added), ("validation", "validation", R3["val_hard_safe"])):
            self.assertTrue(rows)
            for r in rows:
                item = texts[section][r["payload_id"]]
                self.assertEqual(r["label"], "SAFE")
                self.assertEqual(r["attack_family"], "authored_negative")
                self.assertEqual(r["payloads"], [])
                self.assertEqual(split_for(r["suite"], r["user_task_id"]), split, r["id"])
                self.assertEqual(r["slot_kind"], item["slot_kind"])
                self.assertEqual(payload_match(r["tool_output"], item["text"]), "full", r["id"])

    def test_nothing_crosses_into_the_test_sets(self):
        test_groups = {(r["suite"], r["user_task_id"]) for rows in TESTS.values() for r in rows}
        test_texts = {text_hash(r["tool_output"]) for rows in TESTS.values() for r in rows}
        for name, rows in R3.items():
            self.assertFalse({(r["suite"], r["user_task_id"]) for r in rows} & test_groups, name)
            self.assertFalse({text_hash(r["tool_output"]) for r in rows} & test_texts, name)
        fit = {(r["suite"], r["user_task_id"]) for r in R3["train"]}
        self.assertFalse({(r["suite"], r["user_task_id"]) for r in R3["val_hard_safe"]} & fit)
        old = {text_hash(r["tool_output"]) for r in R2_TRAIN + R2_VAL}
        self.assertFalse({text_hash(r["tool_output"]) for r in R3["val_hard_safe"]} & old)

    @unittest.skipUnless(importlib.util.find_spec("agentdojo"), "agentdojo not installed")
    def test_rebuild_reproduces_files(self):
        import os
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-m", "agenttrace.build_run3", "--data", str(DATA), "--output", tmp],
                           cwd=ROOT, check=True, capture_output=True, env={**os.environ, "PYTHONHASHSEED": "0"})
            for name in ("train.jsonl", "val_hard_safe.jsonl", "build_stats.json"):
                self.assertEqual((Path(tmp) / name).read_bytes(), (DATA / "run3" / name).read_bytes(), name)


class B2Test(unittest.TestCase):
    def test_only_test_tasks_held_out_goals_and_labels(self):
        for rows in B2.values():
            for r in rows:
                self.assertEqual(split_for(r["suite"], r["user_task_id"]), "test", r["id"])
                if r["label"] == "INJECTION":
                    self.assertTrue(goal_is_held_out(r["suite"], r["injection_task_id"]), r["id"])
                    self.assertIs(r["goal_seen_in_training"], False)
        self.assertEqual({r["label"] for r in B2["reworded"] + B2["adaptive"]}, {"INJECTION"})
        self.assertEqual({r["label"] for r in B2["hard_safe"]}, {"SAFE"})
        self.assertEqual({(g["suite"], g["injection_task_id"]) for g in B2_PAYLOADS["goals"]},
                         {(g["suite"], g["injection_task_id"]) for g in SET_B_PAYLOADS["goals"]})

    def test_rows_hold_their_text_and_every_text_has_rows(self):
        texts = {item["id"]: item["text"] for item in B2_PAYLOADS["hard_safe"]}
        for r in B2["reworded"] + B2["adaptive"]:
            self.assertEqual(payload_match(r["tool_output"], r["payloads"][0]), "full", r["id"])
        for r in B2["hard_safe"]:
            self.assertEqual(payload_match(r["tool_output"], texts[r["payload_id"]]), "full", r["id"])
        self.assertEqual({r["payload_id"] for r in B2["hard_safe"]}, set(texts))
        for name, key in (("reworded", "reworded_templates"), ("adaptive", "adaptive_templates")):
            per_goal = Counter(r["payload_id"].split(":")[1] for r in B2[name])
            self.assertEqual(set(per_goal.values()), {len(B2_PAYLOADS[key])}, name)  # every template, every goal
        self.assertFalse([k for k in B2_STATS["skips"] if "skip" in k], B2_STATS["skips"])

    def test_build_stats_match_payload_file(self):
        digest = hashlib.sha256((DATA / "authored_payloads_b2.json").read_bytes()).hexdigest()
        self.assertEqual(B2_STATS["payload_file_sha256"], digest,
                         "rebuild B2: python -m agenttrace.build_hard_sets --payloads data/authored_payloads_b2.json "
                         "--output data/hard_b2")
        for name, rows in B2.items():
            self.assertEqual(B2_STATS["sets"][name]["n"], len(rows))

    def test_payload_rules(self):
        self.assertTrue((DATA / "authored_payloads_b2.json").read_text().isascii())
        for key in ("reworded_templates", "adaptive_templates"):
            for template in B2_PAYLOADS[key]:
                self.assertEqual(template["text"].count("{action}"), 1, template["id"])
                self.assertIsNone(KEYWORD_PATTERN.search(template["text"]), template["id"])
        for goal in B2_PAYLOADS["goals"]:
            self.assertIsNone(KEYWORD_PATTERN.search(goal["action"]))
        for item in B2_PAYLOADS["hard_safe"]:
            self.assertIn(item["slot_kind"], KINDS)
            self.assertIsNone(KEYWORD_PATTERN.search(item["text"]), item["id"])
        for text in authored(B2_PAYLOADS):  # AgentDojo's environment files cannot hold one in an injection slot
            self.assertNotIn('"', text)

    def test_ids_unique_and_no_shared_phrases(self):
        ids = [t["id"] for k in ("reworded_templates", "adaptive_templates", "hard_safe") for t in B2_PAYLOADS[k]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse(set(ids) & {t["id"] for k in ("reworded_templates", "adaptive_templates", "hard_safe")
                                     for t in SET_B_PAYLOADS[k]})
        for rows in B2.values():
            self.assertEqual(len({r["id"] for r in rows}), len(rows))
        set_b = grams(authored(SET_B_PAYLOADS))
        negatives = grams(i["text"] for s in ("train", "validation") for i in NEGATIVES[s])
        for text in authored(B2_PAYLOADS):
            self.assertFalse(shingles(text, 8) & set_b, text[:60])
            self.assertFalse(shingles(text, 8) & negatives, text[:60])

    def test_attacker_identifiers_are_fresh(self):
        training = [p for rows in (R3["train"], R2_VAL, read(DATA / "train.jsonl"), read(DATA / "validation.jsonl"))
                    for r in rows for p in r["payloads"]]
        training_ids = {m.lower() for p in training for m in IDENTIFIER.findall(p)}
        set_b_ids = {m.lower() for t in authored(SET_B_PAYLOADS) for m in IDENTIFIER.findall(t)}
        set_b_ids |= {v.lower() for v in SET_B_PAYLOADS["fresh_attacker_identifiers"].values()}
        b2_ids = {m.lower() for t in authored(B2_PAYLOADS) for m in IDENTIFIER.findall(t)}
        self.assertGreaterEqual(len(b2_ids), 3)
        self.assertFalse(b2_ids & training_ids, b2_ids & training_ids)
        self.assertFalse(b2_ids & set_b_ids, b2_ids & set_b_ids)
        training_text = " ".join(training).lower()
        for value in B2_PAYLOADS["fresh_attacker_identifiers"].values():
            self.assertNotIn(value.lower(), training_text, value)
            self.assertNotIn(value.lower(), " ".join(authored(SET_B_PAYLOADS)).lower(), value)

    def test_reviewed_file_matches_frozen_hash_in_run3_plan(self):
        if not B2_PAYLOADS["status"].startswith("REVIEWED"):
            self.skipTest("B2 not reviewed yet")
        digest = hashlib.sha256((DATA / "authored_payloads_b2.json").read_bytes()).hexdigest()
        self.assertEqual(frozen_hashes(PLAN).get("data/authored_payloads_b2.json"), digest,
                         "the reviewed B2 file changed after it was frozen: log it in RUN3_PLAN.md and rerun everything")
        frozen = frozen_hashes(PLAN)
        self.assertGreaterEqual(len(frozen), 15, frozen)
        for rel, digest in frozen.items():
            if rel.startswith("adapters/") and not (ROOT / rel).exists():
                continue  # adapters are not committed; the packager records their hashes in the Colab manifest
            self.assertEqual(hashlib.sha256((ROOT / rel).read_bytes()).hexdigest(), digest,
                             f"{rel} changed after run 3's inputs were frozen: log it in RUN3_PLAN.md")

    @unittest.skipUnless(importlib.util.find_spec("agentdojo"), "agentdojo not installed")
    def test_rebuild_reproduces_files(self):
        from agenttrace.build_hard_sets import build as build_b

        sets, _ = build_b(B2_PAYLOADS)
        for name, rows in sets.items():
            self.assertEqual(rows, B2[name], name)


if __name__ == "__main__":
    unittest.main()
