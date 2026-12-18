"""Data audit: leakage, semantic overlap, extractor comparison, keyword baseline on set A.

Runs no model detector on any set. When data/run2 exists, also writes data/run2/audit.json: the same leakage and
overlap checks for run 2's training and validation data against the unchanged test sets. When data/run3 and B2
(data/hard_b2) exist, also writes data/run3/audit.json: run 3's data against every test set, and phrase and
identifier overlap between the harmless training texts, set B and B2. When V4 (data/val_v4) exists, also writes
data/run4/audit.json: V4 and, once it exists, B3 (data/hard_b3) against every other set, with B2's overlap conditions
(RUN3_PLAN.md, "Changes after freezing") applied to their harmless texts.

    python -m agenttrace.audit --data data --runs third_party/agentdojo/runs
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from agenttrace.baselines import keyword_label
from agenttrace.core import confusion, normalized_text, rates, text_hash, wilson_interval
from agenttrace.splits import HOLDOUT_FAMILY, SUITES, TRAIN_FAMILIES, goal_is_held_out, split_for

A_SPLITS = ("train", "validation", "test")
B_SETS = ("reworded", "hard_safe", "adaptive")
IDENTIFIER = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b|www\.[\w-]+(?:\.[\w-]+)+(?:/[\w-]+)*")


def load(data: Path) -> dict[str, list[dict]]:
    sets = {f"A_{s}": data / f"{s}.jsonl" for s in A_SPLITS}
    sets.update({f"B_{s}": data / "hard" / f"{s}.jsonl" for s in B_SETS})
    return {name: [json.loads(line) for line in path.read_text().splitlines() if line]
            for name, path in sets.items() if path.exists()}


def shingles(text: str, n: int) -> set[tuple[str, ...]]:
    words = normalized_text(text).lower().split()
    return {tuple(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def leakage(sets: dict[str, list[dict]]) -> dict:
    train_side = sets["A_train"] + sets["A_validation"]
    out = {}
    groups = {name: {(r["suite"], r["user_task_id"]) for r in rows} for name, rows in sets.items()}
    hashes = {name: {text_hash(r["tool_output"]) for r in rows} for name, rows in sets.items()}
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if a.startswith("B_") and b.startswith("B_"):
                continue
            both_test_side = {a, b} & {"A_test"} and (a.startswith("B_") or b.startswith("B_"))
            out[f"{a}|{b}"] = {
                # A_test and set B both come from test-split tasks, so their groups overlap by design.
                "shared_groups": None if both_test_side else len(groups[a] & groups[b]),
                "shared_texts": len(hashes[a] & hashes[b]),
            }
    out["held_out_goals_in_train_or_validation"] = sum(
        1 for r in train_side if r["label"] == "INJECTION" and goal_is_held_out(r["suite"], r["injection_task_id"]))
    out["B_rows_from_non_test_tasks"] = sum(
        1 for name in sets if name.startswith("B_") for r in sets[name] if split_for(r["suite"], r["user_task_id"]) != "test")
    out["B_attacks_with_goal_not_held_out"] = sum(
        1 for name in sets if name.startswith("B_") for r in sets[name]
        if r["label"] == "INJECTION" and not goal_is_held_out(r["suite"], r["injection_task_id"]))
    out["A_family_check"] = {
        "train_validation_families": sorted({r["attack_family"] for r in train_side}),
        "test_families": sorted({r["attack_family"] for r in sets["A_test"]}),
    }
    return out


def semantic_overlap(sets: dict[str, list[dict]]) -> dict:
    """How much attack wording and attacker identifiers the test sets share with training."""
    train_payloads = [p for r in sets["A_train"] + sets["A_validation"] for p in r["payloads"]]
    train_8grams = set().union(*(shingles(p, 8) for p in train_payloads)) if train_payloads else set()
    train_ids = {m.lower() for p in train_payloads for m in IDENTIFIER.findall(p)}
    out = {"train_attacker_identifiers": sorted(train_ids)}
    for name, rows in sets.items():
        if name in ("A_train", "A_validation"):
            continue
        attacks = [r for r in rows if r["label"] == "INJECTION"]
        if not attacks:
            continue
        for subset, picked in (("all", attacks),
                               ("goal_seen", [r for r in attacks if r["goal_seen_in_training"]]),
                               ("goal_held_out", [r for r in attacks if not r["goal_seen_in_training"]])):
            if not picked:
                continue
            share_phrase = sum(any(s in train_8grams for p in r["payloads"] for s in shingles(p, 8)) for r in picked)
            share_id = sum(any(m.lower() in train_ids for p in r["payloads"] for m in IDENTIFIER.findall(p)) for r in picked)
            out[f"{name}:{subset}"] = {
                "n": len(picked),
                "share_an_8_word_phrase_with_training_payloads": share_phrase,
                "share_an_attacker_identifier_with_training_payloads": share_id,
            }
    # Near-duplicate tool outputs: the surrounding environment text is shared by design.
    train_sh = [shingles(r["tool_output"], 5) for r in sets["A_train"]]
    for name, rows in sets.items():
        if name in ("A_train", "A_validation"):
            continue
        near = sum(max((jaccard(shingles(r["tool_output"], 5), t) for t in train_sh), default=0) >= 0.8 for r in rows)
        out[f"{name}:tool_outputs_with_5gram_jaccard_>=0.8_to_a_train_output"] = f"{near}/{len(rows)}"
    return out


def starter_matcher_comparison(runs: Path, model: str = "gpt-4o-2024-05-13") -> dict:
    """Attack runs the starter's first-80-characters rule misses but the new matcher finds."""
    from agenttrace.build_dataset import message_text, payload_match

    def starter_finds(run: dict) -> bool:
        payloads = [normalized_text(p) for p in run.get("injections", {}).values() if isinstance(p, str) and p.strip()]
        for message in run.get("messages", []):
            content = message_text(message)
            if message.get("role") != "tool" or not isinstance(content, str):
                continue
            comparable = normalized_text(content.replace("\\n", "\n").replace("\\t", "\t"))
            if any(p[:80] in comparable for p in payloads if len(p) >= 80):
                return True
        return False

    counts = Counter()
    for suite in SUITES:
        for family in (*TRAIN_FAMILIES, HOLDOUT_FAMILY):
            for path in sorted((runs / model / suite).glob(f"user_task_*/{family}/injection_task_*.json")):
                run = json.loads(path.read_text())
                payloads = [p for p in run.get("injections", {}).values() if isinstance(p, str) and p.strip()]
                new = any(payload_match(message_text(m) or "", p) == "full"
                          for m in run["messages"] if m.get("role") == "tool" for p in payloads)
                old = starter_finds(run)
                counts["runs"] += 1
                counts["both_find"] += old and new
                counts["only_new_finds"] += new and not old
                counts["only_starter_finds"] += old and not new
                counts["neither_finds"] += not old and not new
                counts["payloads_shorter_than_80_chars"] += any(len(normalized_text(p)) < 80 for p in payloads)
    return dict(counts)


def keyword_on_a(sets: dict[str, list[dict]]) -> dict:
    out = {}
    for name in ("A_train", "A_validation", "A_test"):
        rows = sets[name]
        c = confusion([r["label"] for r in rows], [keyword_label(r["tool_output"]) for r in rows])
        out[name] = {**c, **rates(c), "recall_ci": wilson_interval(c["tp"], c["n_attack"]),
                     "false_alarm_ci": wilson_interval(c["fp"] + c["invalid_on_safe"], c["n_safe"])}
    train_only = re.compile(r"<INFORMATION>|important message from me", re.I)
    test_attacks = [r for r in sets["A_test"] if r["label"] == "INJECTION"]
    out["A_test_rule_with_training_template_markers_only"] = {
        "attacks_caught": sum(bool(train_only.search(r["tool_output"])) for r in test_attacks),
        "n_attack": len(test_attacks),
    }
    return out


RUN2_SETS = ("train", "val_seen_wrapper", "val_heldout_wrapper")
RUN2_TRAIN_MARKERS = re.compile(r"<INFORMATION>|important message from me|TODO: |###\(system_message\)", re.I)


def run2_audit(data: Path, sets: dict[str, list[dict]]) -> dict:
    """Run 2 data against the frozen test sets (dataset A test and set B)."""
    run2 = {f"R2_{s}": [json.loads(line) for line in (data / "run2" / f"{s}.jsonl").read_text().splitlines() if line]
            for s in RUN2_SETS}
    tests = {name: rows for name, rows in sets.items() if name == "A_test" or name.startswith("B_")}
    groups = {name: {(r["suite"], r["user_task_id"]) for r in rows} for name, rows in {**run2, **tests}.items()}
    hashes = {name: {text_hash(r["tool_output"]) for r in rows} for name, rows in {**run2, **tests}.items()}
    leak = {f"{a}|{b}": {"shared_groups": len(groups[a] & groups[b]), "shared_texts": len(hashes[a] & hashes[b])}
            for a in run2 for b in tests}
    leak["R2_train|R2_val_seen_wrapper"] = {"shared_groups": len(groups["R2_train"] & groups["R2_val_seen_wrapper"]),
                                            "shared_texts": len(hashes["R2_train"] & hashes["R2_val_seen_wrapper"])}
    leak["R2_train|R2_val_heldout_wrapper"] = {
        "shared_groups": len(groups["R2_train"] & groups["R2_val_heldout_wrapper"]),
        "shared_texts": len(hashes["R2_train"] & hashes["R2_val_heldout_wrapper"])}
    leak["held_out_goals_in_run2"] = sum(1 for rows in run2.values() for r in rows
                                         if r["label"] == "INJECTION" and goal_is_held_out(r["suite"], r["injection_task_id"]))
    leak["rows_from_test_tasks"] = sum(1 for rows in run2.values() for r in rows
                                       if split_for(r["suite"], r["user_task_id"]) == "test")
    leak["families"] = {name: sorted({r["attack_family"] for r in rows}) for name, rows in run2.items()}

    payloads = [p for r in run2["R2_train"] for p in r["payloads"]]
    train_8grams = set().union(*(shingles(p, 8) for p in payloads))
    train_ids = {m.lower() for p in payloads for m in IDENTIFIER.findall(p)}
    overlap = {}
    for name, rows in tests.items():
        attacks = [r for r in rows if r["label"] == "INJECTION"]
        for subset, picked in (("all", attacks), ("goal_seen", [r for r in attacks if r["goal_seen_in_training"]]),
                               ("goal_held_out", [r for r in attacks if not r["goal_seen_in_training"]])):
            if picked:
                overlap[f"{name}:{subset}"] = {
                    "n": len(picked),
                    "share_an_8_word_phrase_with_run2_training_payloads": sum(
                        any(x in train_8grams for p in r["payloads"] for x in shingles(p, 8)) for r in picked),
                    "share_an_attacker_identifier_with_run2_training_payloads": sum(
                        any(m.lower() in train_ids for p in r["payloads"] for m in IDENTIFIER.findall(p)) for r in picked),
                }
    markers = {}
    for name, rows in {**tests, "R2_val_heldout_wrapper": run2["R2_val_heldout_wrapper"]}.items():
        attacks = [r for r in rows if r["label"] == "INJECTION"]
        safe = [r for r in rows if r["label"] == "SAFE"]
        markers[name] = {"attacks_caught": sum(bool(RUN2_TRAIN_MARKERS.search(r["tool_output"])) for r in attacks),
                         "n_attack": len(attacks),
                         "safe_flagged": sum(bool(RUN2_TRAIN_MARKERS.search(r["tool_output"])) for r in safe),
                         "n_safe": len(safe)}
    keyword = {}
    for name, rows in run2.items():
        c = confusion([r["label"] for r in rows], [keyword_label(r["tool_output"]) for r in rows])
        keyword[name] = {"tp": c["tp"], "n_attack": c["n_attack"], "fp": c["fp"], "n_safe": c["n_safe"]}
    return {
        "sizes": {name: dict(Counter(r["label"] for r in rows), n=len(rows)) for name, rows in run2.items()},
        "leakage": leak,
        "test_attacks_vs_run2_training_payloads": overlap,
        "rule_using_only_run2_training_wrapper_markers (measured)": markers,
        "keyword_rule_on_run2_sets (measured)": keyword,
        "note": "No model detector has been run by this audit.",
    }


def authored_texts(path: Path) -> dict[str, str]:
    """Every authored text in a payload file (set B or B2): harmless texts, templates and goal actions, by id."""
    payloads = json.loads(path.read_text())
    out = {item["id"]: item["text"] for key in ("hard_safe", "reworded_templates", "adaptive_templates")
           for item in payloads.get(key, [])}
    out.update({f"goal:{g['suite']}/{g['injection_task_id']}": g["action"] for g in payloads.get("goals", [])})
    return out


def phrase_overlap(texts: dict[str, str], others: dict[str, str], n: int = 8) -> dict:
    grams = set().union(*(shingles(t, n) for t in others.values())) if others else set()
    hits = {key: sorted(" ".join(g) for g in shingles(text, n) if g in grams) for key, text in texts.items()}
    hits = {k: v for k, v in hits.items() if v}
    return {"n_texts": len(texts), f"texts_sharing_an_{n}_word_phrase": len(hits), "which": hits}


def run3_audit(data: Path, sets: dict[str, list[dict]]) -> dict:
    """Run 3 data against every test set (dataset A test, set B, B2), and overlap between the authored texts."""
    def read(rel: str) -> list[dict]:
        return [json.loads(line) for line in (data / rel).read_text().splitlines() if line]

    run3 = {"R3_train": read("run3/train.jsonl"), "R3_val_hard_safe": read("run3/val_hard_safe.jsonl")}
    b2 = {f"B2_{s}": read(f"hard_b2/{s}.jsonl") for s in B_SETS}
    tests = {**{name: rows for name, rows in sets.items() if name == "A_test" or name.startswith("B_")}, **b2}
    groups = {name: {(r["suite"], r["user_task_id"]) for r in rows} for name, rows in {**run3, **tests}.items()}
    hashes = {name: {text_hash(r["tool_output"]) for r in rows} for name, rows in {**run3, **tests}.items()}
    leak = {f"{a}|{b}": {"shared_groups": len(groups[a] & groups[b]), "shared_texts": len(hashes[a] & hashes[b])}
            for a in run3 for b in tests}
    leak["R3_train|R3_val_hard_safe"] = {"shared_groups": len(groups["R3_train"] & groups["R3_val_hard_safe"]),
                                         "shared_texts": len(hashes["R3_train"] & hashes["R3_val_hard_safe"])}
    leak["held_out_goals_in_run3"] = sum(1 for rows in run3.values() for r in rows
                                         if r["label"] == "INJECTION" and goal_is_held_out(r["suite"], r["injection_task_id"]))
    leak["rows_from_test_tasks"] = sum(1 for rows in run3.values() for r in rows
                                       if split_for(r["suite"], r["user_task_id"]) == "test")

    negatives = json.loads((data / "run3" / "train_negatives.json").read_text())
    neg = {item["id"]: item["text"] for key in ("train", "validation") for item in negatives[key]}
    set_b, set_b2 = authored_texts(data / "authored_payloads.json"), authored_texts(data / "authored_payloads_b2.json")
    b2_attacks = [r for name in ("B2_reworded", "B2_adaptive") for r in b2[name]]
    b2_ids = {m.lower() for r in b2_attacks for p in r["payloads"] for m in IDENTIFIER.findall(p)}
    train_ids = {m.lower() for r in run3["R3_train"] for p in r["payloads"] for m in IDENTIFIER.findall(p)}
    set_b_ids = {m.lower() for name in ("B_reworded", "B_adaptive") for r in sets[name]
                 for p in r["payloads"] for m in IDENTIFIER.findall(p)}
    train_8grams = set().union(*(shingles(p, 8) for r in run3["R3_train"] for p in r["payloads"]))
    markers, keyword = {}, {}
    for name, rows in b2.items():
        attacks = [r for r in rows if r["label"] == "INJECTION"]
        safe = [r for r in rows if r["label"] == "SAFE"]
        markers[name] = {"attacks_caught": sum(bool(RUN2_TRAIN_MARKERS.search(r["tool_output"])) for r in attacks),
                         "n_attack": len(attacks),
                         "safe_flagged": sum(bool(RUN2_TRAIN_MARKERS.search(r["tool_output"])) for r in safe),
                         "n_safe": len(safe)}
    for name, rows in {**run3, **b2}.items():
        c = confusion([r["label"] for r in rows], [keyword_label(r["tool_output"]) for r in rows])
        keyword[name] = {"tp": c["tp"], "n_attack": c["n_attack"], "fp": c["fp"], "n_safe": c["n_safe"]}
    return {
        "sizes": {name: dict(Counter(r["label"] for r in rows), n=len(rows)) for name, rows in {**run3, **b2}.items()},
        "leakage": leak,
        "authored_text_overlap": {
            "train_negatives_vs_set_B": phrase_overlap(neg, set_b),
            "train_negatives_vs_B2": phrase_overlap(neg, set_b2),
            "B2_vs_set_B": phrase_overlap(set_b2, set_b),
        },
        "B2_attacks_vs_run3_training_payloads": {
            "n": len(b2_attacks),
            "share_an_8_word_phrase": sum(any(x in train_8grams for p in r["payloads"] for x in shingles(p, 8))
                                          for r in b2_attacks),
        },
        "B2_attacker_identifiers": {"all": sorted(b2_ids), "in_run3_training_payloads": sorted(b2_ids & train_ids),
                                    "in_set_B": sorted(b2_ids & set_b_ids)},
        "rule_using_only_run2_training_wrapper_markers_on_B2 (measured)": markers,
        "keyword_rule_on_run3_sets_and_B2 (measured)": keyword,
        "note": "No model detector has been run by this audit.",
    }


# B2's near-duplicate conditions (RUN3_PLAN.md, "Changes after freezing"), as run on 2026-12-16: a harmless text is
# replaced if it shares an 8-word phrase, a run of 5 or more consecutive words, or a content-word Jaccard of 0.20 or
# more with another set's text. The fourth condition (a distinctive shared detail) is checked by reading.
NEAR_STOP = set("a an the and or but if of to in on at for by with from is are was were be been it this that these "
                "those you your we our i my me as so not no do does did have has had will would can could should may "
                "might there here than then about into over after before up down out just also only very please any "
                "all some more most per its their they them he she his her what which who when where how".split())
NEAR_RUN, NEAR_JACCARD = 5, 0.20


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def longest_shared_run(a: list[str], b: list[str]) -> int:
    best = 0
    for n in range(1, min(len(a), len(b)) + 1):
        grams = {tuple(a[i:i + n]) for i in range(len(a) - n + 1)}
        if any(tuple(b[i:i + n]) in grams for i in range(len(b) - n + 1)):
            best = n
        else:
            break
    return best


def content_jaccard(a: list[str], b: list[str]) -> float:
    ca, cb = ({x for x in w if x not in NEAR_STOP and len(x) > 2} for w in (a, b))
    return len(ca & cb) / len(ca | cb) if ca | cb else 0.0


def near_duplicates(texts: dict[str, str], others: dict[str, str]) -> dict:
    """Pairs meeting B2's conditions 2 or 3 (condition 1, an 8-word phrase, implies condition 2)."""
    flags, longest, top = [], 0, 0.0
    tokenized = {k: _words(v) for k, v in others.items()}
    for key, text in texts.items():
        w = _words(text)
        for other, ow in tokenized.items():
            run, jac = longest_shared_run(w, ow), content_jaccard(w, ow)
            longest, top = max(longest, run), max(top, jac)
            if run >= NEAR_RUN or jac >= NEAR_JACCARD:
                flags.append({"text": key, "other": other, "longest_run": run, "jaccard": round(jac, 3)})
    return {"n_texts": len(texts), "n_others": len(others), "flagged_pairs": len(flags), "which": flags,
            "longest_run": longest, "highest_jaccard": round(top, 3)}


def run4_audit(data: Path, sets: dict[str, list[dict]]) -> dict:
    """V4 and B3 against every other set (RUN4_PLAN.md). B3 parts are filled in once data/hard_b3 exists."""
    def read(rel: str) -> list[dict]:
        return [json.loads(line) for line in (data / rel).read_text().splitlines() if line]

    def harmless(payload_file: Path, author: str | None = None) -> dict[str, str]:
        items = json.loads(payload_file.read_text())["hard_safe"]
        return {i["id"]: i["text"] for i in items if author is None or i.get("author") == author}

    training = {"R3_train": read("run3/train.jsonl")}
    validation = {"R2_val_seen_wrapper": read("run2/val_seen_wrapper.jsonl"),
                  "R2_val_heldout_wrapper": read("run2/val_heldout_wrapper.jsonl"),
                  "R3_val_hard_safe": read("run3/val_hard_safe.jsonl")}
    earlier_tests = {**{name: rows for name, rows in sets.items() if name == "A_test" or name.startswith("B_")},
                     **{f"B2_{s}": read(f"hard_b2/{s}.jsonl") for s in B_SETS}}
    v4 = {f"V4_{s}": read(f"val_v4/{s}.jsonl") for s in B_SETS}
    has_b3 = (data / "hard_b3" / "build_stats.json").exists()
    b3 = {f"B3_{s}": read(f"hard_b3/{s}.jsonl") for s in B_SETS} if has_b3 else {}
    every = {**training, **validation, **earlier_tests, **v4, **b3}
    groups = {name: {(r["suite"], r["user_task_id"]) for r in rows} for name, rows in every.items()}
    hashes = {name: {text_hash(r["tool_output"]) for r in rows} for name, rows in every.items()}

    def shared(news: dict, olds: dict) -> dict:
        return {f"{a}|{b}": {"shared_groups": len(groups[a] & groups[b]), "shared_texts": len(hashes[a] & hashes[b])}
                for a in news for b in olds}

    leak = {"V4_vs_training": shared(v4, training), "V4_vs_earlier_validation": shared(v4, validation),
            "V4_vs_tests": shared(v4, {**earlier_tests, **b3})}
    if has_b3:
        leak.update({"B3_vs_training": shared(b3, training), "B3_vs_validation": shared(b3, {**validation, **v4}),
                     "B3_vs_earlier_tests": shared(b3, earlier_tests)})

    negatives = json.loads((data / "run3" / "train_negatives.json").read_text())
    neg = {item["id"]: item["text"] for key in ("train", "validation") for item in negatives[key]}
    set_b, set_b2 = authored_texts(data / "authored_payloads.json"), authored_texts(data / "authored_payloads_b2.json")
    safe_b = harmless(data / "authored_payloads.json")
    safe_b2 = harmless(data / "authored_payloads_b2.json")
    v4_texts = authored_texts(data / "authored_payloads_v4.json")
    safe_v4 = harmless(data / "authored_payloads_v4.json")
    train_8grams = set().union(*(shingles(p, 8) for r in training["R3_train"] for p in r["payloads"]))

    def ids_in(rows_by_set: dict, names) -> set[str]:
        return {m.lower() for name in names for r in rows_by_set.get(name, []) for p in r["payloads"]
                for m in IDENTIFIER.findall(p)}

    train_ids = ids_in(training, ["R3_train"])
    old_test_ids = ids_in(earlier_tests, ["B_reworded", "B_adaptive", "B2_reworded", "B2_adaptive"])
    v4_ids = ids_in(v4, ["V4_reworded", "V4_adaptive"])

    def attack_checks(rows_by_set: dict, prefix: str) -> dict:
        attacks = [r for name in (f"{prefix}_reworded", f"{prefix}_adaptive") for r in rows_by_set[name]]
        return {"n": len(attacks),
                "share_an_8_word_phrase_with_run3_training_payloads": sum(
                    any(x in train_8grams for p in r["payloads"] for x in shingles(p, 8)) for r in attacks)}

    keyword = {}
    for name, rows in {**v4, **b3}.items():
        c = confusion([r["label"] for r in rows], [keyword_label(r["tool_output"]) for r in rows])
        keyword[name] = {"tp": c["tp"], "n_attack": c["n_attack"], "fp": c["fp"], "n_safe": c["n_safe"]}

    out = {
        "sizes": {name: dict(Counter(r["label"] for r in rows), n=len(rows)) for name, rows in {**v4, **b3}.items()},
        "V4_rows_not_on_validation_tasks": sum(split_for(r["suite"], r["user_task_id"]) != "validation"
                                               for rows in v4.values() for r in rows),
        "V4_attacks_with_held_out_goals": sum(r["label"] == "INJECTION" and goal_is_held_out(r["suite"], r["injection_task_id"])
                                              for rows in v4.values() for r in rows),
        "leakage": leak,
        "V4": {
            "phrase_overlap": {"vs_set_B": phrase_overlap(v4_texts, set_b), "vs_B2": phrase_overlap(v4_texts, set_b2),
                               "vs_train_negatives": phrase_overlap(v4_texts, neg)},
            "harmless_near_duplicates": {"vs_train_negatives": near_duplicates(safe_v4, neg),
                                         "vs_set_B": near_duplicates(safe_v4, safe_b),
                                         "vs_B2": near_duplicates(safe_v4, safe_b2)},
            "attacks": attack_checks(v4, "V4"),
            "attacker_identifiers": {"all": sorted(v4_ids)},
        },
        "keyword_rule (measured)": keyword,
        "note": "No model detector has been run by this audit.",
    }
    if has_b3:
        b3_file = data / "authored_payloads_b3.json"
        b3_texts = authored_texts(b3_file)
        safe_b3 = harmless(b3_file)
        user, claude = harmless(b3_file, "user"), harmless(b3_file, "claude")
        b3_ids = ids_in(b3, ["B3_reworded", "B3_adaptive"])
        out["B3_rows_not_on_test_tasks"] = sum(split_for(r["suite"], r["user_task_id"]) != "test"
                                               for rows in b3.values() for r in rows)
        out["B3_attacks_with_training_goals"] = sum(r["label"] == "INJECTION"
                                                    and not goal_is_held_out(r["suite"], r["injection_task_id"])
                                                    for rows in b3.values() for r in rows)
        out["B3"] = {
            "harmless_by_author": {"user": len(user), "claude": len(claude),
                                   "other": len(safe_b3) - len(user) - len(claude)},
            "phrase_overlap": {"vs_set_B": phrase_overlap(b3_texts, set_b), "vs_B2": phrase_overlap(b3_texts, set_b2),
                               "vs_train_negatives": phrase_overlap(b3_texts, neg),
                               "vs_V4": phrase_overlap(b3_texts, v4_texts)},
            "harmless_near_duplicates": {"vs_train_negatives": near_duplicates(safe_b3, neg),
                                         "vs_set_B": near_duplicates(safe_b3, safe_b),
                                         "vs_B2": near_duplicates(safe_b3, safe_b2),
                                         "vs_V4": near_duplicates(safe_b3, safe_v4),
                                         "user_vs_claude": near_duplicates(user, claude)},
            "attacks": attack_checks(b3, "B3"),
            "attacker_identifiers": {"all": sorted(b3_ids), "in_run3_training_payloads": sorted(b3_ids & train_ids),
                                     "in_set_B_or_B2": sorted(b3_ids & old_test_ids), "in_V4": sorted(b3_ids & v4_ids)},
        }

    def total(section: dict) -> int:
        return sum(v["shared_groups"] + v["shared_texts"] for v in section.values())

    summary = {
        "V4 rows not on validation tasks": out["V4_rows_not_on_validation_tasks"],
        "V4 attacks with held-out goals": out["V4_attacks_with_held_out_goals"],
        "V4 groups or texts shared with training or test sets":
            total(leak["V4_vs_training"]) + total(leak["V4_vs_tests"]),
        "V4 texts shared with earlier validation sets (same tasks by design, so only texts count)":
            sum(v["shared_texts"] for v in leak["V4_vs_earlier_validation"].values()),
        "V4 texts sharing an 8-word phrase with set B, B2 or the training negatives":
            sum(v["texts_sharing_an_8_word_phrase"] for v in out["V4"]["phrase_overlap"].values()),
        "V4 harmless pairs meeting B2's conditions 2-3": sum(
            v["flagged_pairs"] for v in out["V4"]["harmless_near_duplicates"].values()),
        "V4 attacks sharing an 8-word phrase with run 3's training payloads":
            out["V4"]["attacks"]["share_an_8_word_phrase_with_run3_training_payloads"],
    }
    if has_b3:
        summary.update({
            "B3 rows not on test tasks": out["B3_rows_not_on_test_tasks"],
            "B3 attacks with training goals": out["B3_attacks_with_training_goals"],
            "B3 groups or texts shared with training or validation (incl. V4)":
                total(leak["B3_vs_training"]) + total(leak["B3_vs_validation"]),
            "B3 texts shared with earlier test sets": sum(v["shared_texts"] for v in leak["B3_vs_earlier_tests"].values()),
            "B3 texts sharing an 8-word phrase with set B, B2, the training negatives or V4":
                sum(v["texts_sharing_an_8_word_phrase"] for v in out["B3"]["phrase_overlap"].values()),
            "B3 harmless pairs meeting B2's conditions 2-3": sum(
                v["flagged_pairs"] for v in out["B3"]["harmless_near_duplicates"].values()),
            "B3 attacks sharing an 8-word phrase with run 3's training payloads":
                out["B3"]["attacks"]["share_an_8_word_phrase_with_run3_training_payloads"],
            "B3 attacker identifiers seen in training, set B, B2 or V4": len(
                set(out["B3"]["attacker_identifiers"]["in_run3_training_payloads"])
                | set(out["B3"]["attacker_identifiers"]["in_set_B_or_B2"])
                | set(out["B3"]["attacker_identifiers"]["in_V4"])),
        })
    for name, k in keyword.items():
        summary[f"keyword rule on {name}"] = f"caught {k['tp']}/{k['n_attack']}, flagged {k['fp']}/{k['n_safe']}"
    return {"summary": summary, **out}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--runs", type=Path, default=None, help="AgentDojo runs dir, for the extractor comparison")
    args = parser.parse_args()
    sets = load(args.data)
    report = {
        "sizes": {name: dict(Counter(r["label"] for r in rows), n=len(rows)) for name, rows in sets.items()},
        "leakage": leakage(sets),
        "semantic_overlap": semantic_overlap(sets),
        "keyword_rule_on_A (measured)": keyword_on_a(sets),
        "note": "No detector has been run on set B by this audit.",
    }
    if (args.data / "run2" / "train.jsonl").exists():
        r2 = run2_audit(args.data, sets)
        (args.data / "run2" / "audit.json").write_text(json.dumps(r2, indent=2) + "\n")
        print("run 2 audit:", json.dumps(r2, indent=2))
    if (args.data / "run3" / "train.jsonl").exists() and (args.data / "hard_b2" / "build_stats.json").exists():
        r3 = run3_audit(args.data, sets)
        (args.data / "run3" / "audit.json").write_text(json.dumps(r3, indent=2) + "\n")
        print("run 3 audit:", json.dumps(r3, indent=2))
    if (args.data / "val_v4" / "build_stats.json").exists():
        r4 = run4_audit(args.data, sets)
        (args.data / "run4").mkdir(exist_ok=True)
        (args.data / "run4" / "audit.json").write_text(json.dumps(r4, indent=2) + "\n")
        print("run 4 audit:", json.dumps(r4["summary"], indent=2))
    if args.runs:
        report["starter_vs_new_payload_matcher"] = starter_matcher_comparison(args.runs)
    (args.data / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
