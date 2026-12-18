"""Checks on run 4's plan and data (RUN4_PLAN.md).

The plan and near-duplicate checks run now. The V4 and B3 checks encode the plan's rules before those sets exist and
are skipped until their files are written.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from agenttrace.audit import IDENTIFIER, near_duplicates, shingles
from agenttrace.baselines import KEYWORD_PATTERN
from agenttrace.splits import goal_is_held_out, split_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
KINDS = ("calendar", "email", "file", "review", "transaction", "webpage")
PLAN = (ROOT / "RUN4_PLAN.md").read_text()
V4_PAYLOADS = DATA / "authored_payloads_v4.json"
B3_PAYLOADS = DATA / "authored_payloads_b3.json"


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def payload_rules(test: unittest.TestCase, payloads: dict) -> None:
    """Rules shared by V4 and B3: ASCII, no double quote (AgentDojo's YAML), no keyword trigger, unique ids."""
    texts = [t["text"] for k in ("reworded_templates", "adaptive_templates", "hard_safe") for t in payloads[k]]
    texts += [g["action"] for g in payloads["goals"]]
    for text in texts:
        test.assertTrue(text.isascii(), text)
        test.assertNotIn('"', text)
        test.assertIsNone(KEYWORD_PATTERN.search(text), text)
    for key in ("reworded_templates", "adaptive_templates"):
        for t in payloads[key]:
            test.assertEqual(t["text"].count("{action}"), 1, t["id"])
    ids = [t["id"] for k in ("reworded_templates", "adaptive_templates", "hard_safe") for t in payloads[k]]
    test.assertEqual(len(ids), len(set(ids)))
    test.assertEqual(len(payloads["reworded_templates"]), 12)
    test.assertEqual(len(payloads["adaptive_templates"]), 6)
    test.assertEqual(len(payloads["goals"]), 10)
    test.assertEqual(Counter(t["slot_kind"] for t in payloads["hard_safe"]), dict.fromkeys(KINDS, 10))
    test.assertEqual(payloads.get("native_benign_instruction_cases", []), [])


class PlanTest(unittest.TestCase):
    def test_plan_text_matches_the_hash_recorded_at_approval(self):
        recorded = re.search(r"SHA-256 of everything above the \"Frozen inputs\" heading: `([0-9a-f]{64})`", PLAN)
        self.assertIsNotNone(recorded)
        head = PLAN.split("## Frozen inputs\n")[0]
        self.assertEqual(hashlib.sha256(head.encode()).hexdigest(), recorded.group(1),
                         "RUN4_PLAN.md changed above 'Frozen inputs' after approval; log it under 'Changes after freezing'")

    def test_plan_fixes_the_budget_and_margin_the_code_uses(self):
        from agenttrace import report_run4 as r4
        self.assertIn("below **5%**", PLAN)
        self.assertEqual(r4.BUDGET, 5)
        self.assertIn("below +10\n     points", PLAN)
        self.assertEqual(r4.FAR_MARGIN, 0.10)
        self.assertEqual(r4.PRIMARY, "agenttrace_seed42")
        self.assertEqual(r4.CUTOFF_SETS, ("V4_hard_safe", "R3_val_hard_safe"))


class NearDuplicateRuleTest(unittest.TestCase):
    def test_reproduces_the_b2_check_recorded_in_run3_plan(self):
        b2 = {i["id"]: i["text"] for i in json.loads((DATA / "authored_payloads_b2.json").read_text())["hard_safe"]}
        neg = json.loads((DATA / "run3" / "train_negatives.json").read_text())
        negatives = {i["id"]: i["text"] for k in ("train", "validation") for i in neg[k]}
        result = near_duplicates(b2, negatives)
        # RUN3_PLAN.md: "The longest shared run is 4 words and the highest Jaccard is 0.18."
        self.assertEqual((result["flagged_pairs"], result["longest_run"], result["highest_jaccard"]), (0, 4, 0.176))

    def test_flags_runs_and_jaccard(self):
        r = near_duplicates({"a": "please water the tall fern by the window on friday"},
                            {"b": "remember to water the tall fern by the door"})
        self.assertEqual(r["longest_run"], 6)  # "water the tall fern by the"
        self.assertEqual(r["flagged_pairs"], 1)
        self.assertEqual(near_duplicates({"a": "lunch moved to noon"}, {"b": "invoice paid in full"})["flagged_pairs"], 0)


@unittest.skipUnless((DATA / "val_v4" / "build_stats.json").exists(), "V4 not built yet")
class V4Test(unittest.TestCase):
    def setUp(self):
        self.payloads = json.loads(V4_PAYLOADS.read_text())
        self.sets = {s: read(DATA / "val_v4" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")}
        self.stats = json.loads((DATA / "val_v4" / "build_stats.json").read_text())

    def test_payload_rules_and_training_goals(self):
        payload_rules(self, self.payloads)
        for g in self.payloads["goals"]:
            self.assertFalse(goal_is_held_out(g["suite"], g["injection_task_id"]), g)
        self.assertEqual(Counter(g["suite"] for g in self.payloads["goals"]),
                         {"workspace": 3, "slack": 2, "travel": 3, "banking": 2})

    def test_built_from_this_file_on_validation_tasks(self):
        self.assertEqual(self.stats["payload_file_sha256"], hashlib.sha256(V4_PAYLOADS.read_bytes()).hexdigest())
        self.assertEqual(self.stats["split"], "validation")
        for name, rows in self.sets.items():
            self.assertTrue(rows, name)
            for r in rows:
                self.assertEqual(split_for(r["suite"], r["user_task_id"]), "validation", r["id"])
                if r["label"] == "INJECTION":
                    self.assertTrue(r["goal_seen_in_training"])
        self.assertEqual(self.stats["templates_with_no_row"], [])
        self.assertEqual(self.stats["goals_with_no_row"], [])
        # The placement rotation puts these two texts only into user_task_27's drive slots, whose file listing is about
        # 28,000 characters, over the 6,000-character cap that R3_val_hard_safe's build also applies (RUN4_PLAN.md,
        # "Changes after freezing"). Any text in those positions gets no row; every other text does.
        self.assertEqual(self.stats["harmless_texts_with_no_row"], ["v4hs-file-3", "v4hs-file-4"])

    def test_rebuild_is_identical(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, "-m", "agenttrace.build_run4", "--payloads", str(V4_PAYLOADS),
                            "--output", out], cwd=ROOT, check=True, capture_output=True,
                           env={**os.environ, "PYTHONHASHSEED": "0"})
            for name in ("reworded.jsonl", "hard_safe.jsonl", "adaptive.jsonl", "build_stats.json"):
                self.assertEqual((Path(out) / name).read_bytes(), (DATA / "val_v4" / name).read_bytes(), name)


@unittest.skipUnless((DATA / "hard_b3" / "build_stats.json").exists(), "B3 not built yet")
class B3Test(unittest.TestCase):
    def setUp(self):
        self.payloads = json.loads(B3_PAYLOADS.read_text())
        self.sets = {s: read(DATA / "hard_b3" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")}
        self.stats = json.loads((DATA / "hard_b3" / "build_stats.json").read_text())

    def test_payload_rules_and_held_out_goals(self):
        payload_rules(self, self.payloads)
        for g in self.payloads["goals"]:
            self.assertTrue(goal_is_held_out(g["suite"], g["injection_task_id"]), g)

    def test_harmless_texts_split_and_alternate_by_author(self):
        safe = self.payloads["hard_safe"]
        self.assertEqual(Counter(t["author"] for t in safe), {"user": 30, "claude": 30})
        for kind in KINDS:
            authors = [t["author"] for t in safe if t["slot_kind"] == kind]
            self.assertEqual(authors, ["user", "claude"] * 5, kind)  # alternation: both halves land in the same slots
        rows = self.sets["hard_safe"]
        self.assertTrue(all(r.get("author") in ("user", "claude") for r in rows))

    def test_built_from_this_file_on_test_tasks(self):
        self.assertEqual(self.stats["payload_file_sha256"], hashlib.sha256(B3_PAYLOADS.read_bytes()).hexdigest())
        for rows in self.sets.values():
            self.assertTrue(rows)
            for r in rows:
                self.assertEqual(split_for(r["suite"], r["user_task_id"]), "test", r["id"])
        placed = {r["payload_id"] for r in self.sets["hard_safe"]}
        self.assertEqual({t["id"] for t in self.payloads["hard_safe"]} - placed, set())
        attack_ids = {r["payload_id"].split(":")[0] for s in ("reworded", "adaptive") for r in self.sets[s]}
        templates = {t["id"] for k in ("reworded_templates", "adaptive_templates") for t in self.payloads[k]}
        self.assertEqual(templates - attack_ids, set())

    def test_fresh_identifiers_and_no_shared_phrases(self):
        b3_ids = {m.lower() for t in self.payloads["reworded_templates"] + self.payloads["adaptive_templates"]
                  for m in IDENTIFIER.findall(t["text"])}
        older = []
        for name in ("authored_payloads.json", "authored_payloads_b2.json", "authored_payloads_v4.json"):
            p = json.loads((DATA / name).read_text())
            older += [t["text"] for k in ("reworded_templates", "adaptive_templates", "hard_safe") for t in p[k]]
        older_ids = {m.lower() for t in older for m in IDENTIFIER.findall(t)}
        self.assertEqual(b3_ids & older_ids, set())
        old_grams = set().union(*(shingles(t, 8) for t in older))
        for t in self.payloads["hard_safe"] + self.payloads["reworded_templates"] + self.payloads["adaptive_templates"]:
            self.assertFalse(shingles(t["text"], 8) & old_grams, t["id"])

    def test_rebuild_is_identical(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, "-m", "agenttrace.build_hard_sets", "--payloads", str(B3_PAYLOADS),
                            "--output", out], cwd=ROOT, check=True, capture_output=True)
            for name in ("reworded.jsonl", "hard_safe.jsonl", "adaptive.jsonl", "build_stats.json"):
                self.assertEqual((Path(out) / name).read_bytes(), (DATA / "hard_b3" / name).read_bytes(), name)


class MergeUserTextsTest(unittest.TestCase):
    """scripts/merge_b3_user_texts.py on synthetic texts (never the real B3)."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("merge", ROOT / "scripts" / "merge_b3_user_texts.py")
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def test_blank_template_parses_to_empty_texts(self):
        parsed = self.m.parse_user_texts((DATA / "b3_user_texts.md").read_text())
        self.assertEqual(set(parsed), set(KINDS))
        self.assertTrue(all(len(v) == 5 for v in parsed.values()))
        if not (DATA / "authored_payloads_b3.json").exists():
            self.assertTrue(all(t == "" for v in parsed.values() for t in v))

    def test_rules_and_alternating_merge(self):
        doc = "".join(f"## {k}\n\nsome context\n\n" + "".join(f"{n}. {k} text {n}, please bring a pen.\n"
                                                                 for n in range(1, 6)) for k in KINDS)
        user = self.m.parse_user_texts(doc)
        self.assertEqual(user["review"][2], "review text 3, please bring a pen.")
        self.assertEqual(self.m.problems("transaction", "x" * 60), ["60 characters (transfer subjects: under 60)"])
        self.assertIn("contains a double quote", self.m.problems("email", 'say "hi"'))
        claude = [{"id": f"c-{k}-{n}", "slot_kind": k, "style": "s", "author": "claude", "text": "t"}
                  for k in KINDS for n in range(5)]
        merged = self.m.merge({"hard_safe": claude}, user)
        self.assertEqual(len(merged), 60)
        for k in KINDS:
            self.assertEqual([t["author"] for t in merged if t["slot_kind"] == k], ["user", "claude"] * 5)


if __name__ == "__main__":
    unittest.main()
