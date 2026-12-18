"""Run 4's validation set V4, as fixed in RUN4_PLAN.md.

    python -m agenttrace.build_run4 --payloads data/authored_payloads_v4.json --output data/val_v4

V4 is built by set B's code (agenttrace/build_hard_sets.py) on validation-split tasks. Its authored wordings carry
training goals (never the held-out ones), and each harmless text goes into up to 3 validation slots of its kind.
Replays use run 2's frozen clock and PYTHONHASHSEED=0, and rows longer than run 3's length cap are dropped, as
R3_val_hard_safe was built. A row whose tool output equals a row of an earlier set is dropped (earlier sets win).

V4's harmless rows plus R3_val_hard_safe set each detector's cut-off. V4's attacks are reported only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

from agenttrace import build_hard_sets
from agenttrace.build_dataset import write_jsonl
from agenttrace.build_run2 import FROZEN_NOW, MAX_CHARS, REQUIRED_HASH_SEED, frozen_clock
from agenttrace.core import text_hash
from agenttrace.splits import split_for

PAYLOADS = Path("data/authored_payloads_v4.json")
OUTPUT = Path("data/val_v4")
# Every set that existed before V4. B3 is built after V4 and is checked against it by the audit instead, so that
# rebuilding V4 later gives the same bytes.
EARLIER_SETS = (
    "train.jsonl", "validation.jsonl", "test.jsonl",
    "hard/reworded.jsonl", "hard/hard_safe.jsonl", "hard/adaptive.jsonl",
    "hard_b2/reworded.jsonl", "hard_b2/hard_safe.jsonl", "hard_b2/adaptive.jsonl",
    "run2/train.jsonl", "run2/val_seen_wrapper.jsonl", "run2/val_heldout_wrapper.jsonl",
    "run3/train.jsonl", "run3/val_hard_safe.jsonl",
)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def earlier_hashes(data: Path) -> set[str]:
    return {text_hash(r["tool_output"]) for name in EARLIER_SETS for r in read_jsonl(data / name)}


def build(data: Path, payloads_path: Path = PAYLOADS) -> tuple[dict[str, list[dict]], dict]:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        raise RuntimeError("replayed outputs depend on string hashing: run with PYTHONHASHSEED=0 "
                           "(python -m agenttrace.build_run4 does this itself)")
    raw = payloads_path.read_bytes()
    payloads = json.loads(raw)
    if payloads.get("native_benign_instruction_cases"):
        raise ValueError("V4 has no AgentDojo native cases")
    with frozen_clock():
        sets, hard_summary = build_hard_sets.build(payloads, split="validation", max_chars=MAX_CHARS)

    seen = earlier_hashes(data)
    duplicates: Counter = Counter()
    for name, rows in sets.items():
        kept = []
        for row in rows:
            assert split_for(row["suite"], row["user_task_id"]) == "validation", row["id"]
            if text_hash(row["tool_output"]) in seen:
                duplicates[name] += 1
                continue
            kept.append(row)
        sets[name] = kept

    safe_ids = {item["id"] for item in payloads["hard_safe"]}
    template_ids = {t["id"] for key in ("reworded_templates", "adaptive_templates") for t in payloads[key]}
    goal_ids = {f"{g['suite']}/{g['injection_task_id']}" for g in payloads["goals"]}
    attack_rows = sets["reworded"] + sets["adaptive"]
    summary = {
        "plan": "RUN4_PLAN.md",
        "payload_file_sha256": hashlib.sha256(raw).hexdigest(),
        "split": "validation",
        "benchmark_version_for_replay": build_hard_sets.BENCHMARK_VERSION,
        "replay_clock": str(FROZEN_NOW),
        "python_hash_seed": REQUIRED_HASH_SEED,
        "max_chars": MAX_CHARS,
        "placements_per_text": build_hard_sets.HARD_SAFE_PLACEMENTS,
        "earlier_sets": [f"data/{name}" for name in EARLIER_SETS],
        "duplicate_of_earlier_set": dict(sorted(duplicates.items())),
        "harmless_rows_by_kind": dict(sorted(Counter(
            build_hard_sets.slot_kind(r["suite"], r["vector"]) for r in sets["hard_safe"]).items())),
        "harmless_texts_with_no_row": sorted(safe_ids - {r["payload_id"] for r in sets["hard_safe"]}),
        "templates_with_no_row": sorted(template_ids - {r["payload_id"].split(":")[0] for r in attack_rows}),
        "goals_with_no_row": sorted(goal_ids - {r["payload_id"].split(":")[1] for r in attack_rows}),
        **{k: v for k, v in hard_summary.items() if k not in ("benchmark_version", "split", "max_chars", "sets")},
        "sets": {name: {"n": len(rows),
                        "by_suite": dict(sorted(Counter(r["suite"] for r in rows).items())),
                        "by_style": dict(sorted(Counter(r["style"] for r in rows).items()))}
                 for name, rows in sets.items()},
    }
    return sets, summary


def main() -> None:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        os.execve(sys.executable, [sys.executable, "-m", "agenttrace.build_run4", *sys.argv[1:]],
                  {**os.environ, "PYTHONHASHSEED": REQUIRED_HASH_SEED})
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--payloads", type=Path, default=PAYLOADS)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    sets, summary = build(args.data, args.payloads)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in sets.items():
        write_jsonl(args.output / f"{name}.jsonl", rows)
    (args.output / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("harmless_rows_by_kind", "harmless_texts_with_no_row",
                                              "templates_with_no_row", "goals_with_no_row",
                                              "duplicate_of_earlier_set", "skips", "sets")}, indent=1))


if __name__ == "__main__":
    main()
