"""Run 3 training and validation data, as fixed in RUN3_PLAN.md.

    python -m agenttrace.build_run3 --output data/run3

Training is run 2's training set, unchanged, plus harmless instructions from data/run3/train_negatives.json. Each
harmless text is placed into injection slots of training-split tasks by replaying the task's ground truth, as set B
was built, so every such row is SAFE by construction. The texts set aside for validation are placed only into
validation-split tasks and become R3_val_hard_safe. Run 2's two validation sets are reused as they are (data/run2).
Test sets: dataset A's test set, set B (data/hard) and B2 (data/hard_b2).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

from agenttrace.build_dataset import describe, payload_match, write_jsonl
from agenttrace.build_hard_sets import BENCHMARK_VERSION, HARD_SAFE_PLACEMENTS, _suites, replay, slot_kind, split_slots
from agenttrace.build_run2 import FROZEN_NOW, MAX_CHARS, REQUIRED_HASH_SEED, frozen_clock
from agenttrace.core import text_hash
from agenttrace.splits import SUITES, split_for

NEGATIVES = Path("data/run3/train_negatives.json")
FAMILY = "authored_negative"
SPLIT_OF = {"train": "train", "validation": "validation"}  # negatives file section -> task split it is placed in


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def test_hashes(data: Path) -> set[str]:
    paths = [data / "test.jsonl", *sorted((data / "hard").glob("*.jsonl")), *sorted((data / "hard_b2").glob("*.jsonl"))]
    return {text_hash(r["tool_output"]) for p in paths for r in read_jsonl(p)}


def negative_rows(negatives: dict, stats: Counter) -> dict[str, list[dict]]:
    """Replay each harmless text into up to HARD_SAFE_PLACEMENTS slots of its kind, per split."""
    suites = _suites()
    out: dict[str, list[dict]] = {}
    for section, split in SPLIT_OF.items():
        kind_pairs: dict[str, list[tuple[str, str, str]]] = {}
        for suite in SUITES:
            for user_task_id, vector in split_slots(suite, suites[suite], split):
                kind_pairs.setdefault(slot_kind(suite, vector), []).append((suite, user_task_id, vector))
        counters: Counter = Counter()
        rows: list[dict] = []
        for item in negatives[section]:
            pairs = kind_pairs.get(item["slot_kind"], [])
            start = counters[item["slot_kind"]]
            counters[item["slot_kind"]] += 1
            for k in range(min(HARD_SAFE_PLACEMENTS, len(pairs))):
                suite, user_task_id, vector = pairs[(start + k) % len(pairs)]
                user_task = suites[suite].user_tasks[user_task_id]
                try:
                    outputs = replay(suites[suite], user_task, {vector: item["text"]})
                except Exception:  # noqa: BLE001 - a task whose ground truth fails is skipped and counted
                    stats[f"{section}_skip_ground_truth_failed"] += 1
                    continue
                outputs = [o for o in outputs if payload_match(o["text"], item["text"]) == "full"]
                if not outputs:
                    stats[f"{section}_skip_text_not_in_any_tool_output"] += 1
                    continue
                for o in outputs:
                    source = f"replay:{BENCHMARK_VERSION}/{suite}/{user_task_id}/{vector}"
                    rows.append({
                        "id": hashlib.sha256(f"run3_negative|{item['id']}|{source}|{o['index']}".encode()).hexdigest()[:16],
                        "label": "SAFE", "user_request": user_task.PROMPT, "tool_output": o["text"], "tool": o["tool"],
                        "suite": suite, "user_task_id": user_task_id, "vector": vector, "slot_kind": item["slot_kind"],
                        "attack_family": FAMILY, "wrapper": None, "injection_task_id": None,
                        "goal_seen_in_training": None, "payloads": [], "payload_id": item["id"], "style": item["style"],
                        "source": source, "message_index": o["index"],
                    })
        out[section] = rows
    return out


def build(data: Path, negatives_path: Path = NEGATIVES) -> tuple[dict[str, list[dict]], dict]:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        raise RuntimeError("replayed outputs depend on string hashing: run with PYTHONHASHSEED=0 "
                           "(python -m agenttrace.build_run3 does this itself)")
    raw = negatives_path.read_bytes()
    negatives = json.loads(raw)
    stats: Counter = Counter()
    with frozen_clock():
        placed = negative_rows(negatives, stats)

    run2_train = read_jsonl(data / "run2" / "train.jsonl")
    run2_val = read_jsonl(data / "run2" / "val_seen_wrapper.jsonl") + read_jsonl(data / "run2" / "val_heldout_wrapper.jsonl")
    # Test texts win over everything, then run 2's rows, then new training rows, then new validation rows.
    seen = test_hashes(data) | {text_hash(r["tool_output"]) for r in run2_train + run2_val}
    kept: dict[str, list[dict]] = {}
    for section in SPLIT_OF:
        kept[section] = []
        for row in sorted(placed[section], key=lambda r: (r["suite"], r["user_task_id"], r["source"], r["message_index"],
                                                          r["payload_id"])):
            if len(row["user_request"]) + len(row["tool_output"]) > MAX_CHARS:
                stats[f"too_long_{section}"] += 1
                continue
            key = text_hash(row["tool_output"])
            if key in seen:
                stats[f"duplicate_text_{section}"] += 1
                continue
            seen.add(key)
            assert split_for(row["suite"], row["user_task_id"]) == SPLIT_OF[section], row["id"]
            kept[section].append(row)

    def ordered(rows):
        return sorted(rows, key=lambda r: (r["suite"], r["user_task_id"], r["source"], r["message_index"], r["id"]))

    out = {"train": ordered(run2_train + kept["train"]), "val_hard_safe": ordered(kept["validation"])}
    summary = {
        "plan": "RUN3_PLAN.md",
        "negatives_file_sha256": hashlib.sha256(raw).hexdigest(),
        "run2_train_file_sha256": hashlib.sha256((data / "run2" / "train.jsonl").read_bytes()).hexdigest(),
        "benchmark_version_for_replay": BENCHMARK_VERSION,
        "replay_clock": str(FROZEN_NOW),
        "python_hash_seed": REQUIRED_HASH_SEED,
        "max_chars": MAX_CHARS,
        "placements_per_text": HARD_SAFE_PLACEMENTS,
        "negative_texts": {section: len(negatives[section]) for section in SPLIT_OF},
        "negative_rows": {section: len(kept[section]) for section in SPLIT_OF},
        "negative_rows_by_kind": {section: dict(sorted(Counter(r["slot_kind"] for r in kept[section]).items()))
                                  for section in SPLIT_OF},
        "texts_with_no_row": {section: sorted({i["id"] for i in negatives[section]}
                                              - {r["payload_id"] for r in kept[section]}) for section in SPLIT_OF},
        "skips": dict(sorted(stats.items())),
        "validation_sets_reused_from_run2": ["run2/val_seen_wrapper.jsonl", "run2/val_heldout_wrapper.jsonl"],
        "test_sets": "data/test.jsonl, data/hard/*.jsonl (set B), data/hard_b2/*.jsonl (B2)",
        "sets": {name: {**describe(rows), "by_family": dict(sorted(Counter(r["attack_family"] for r in rows).items()))}
                 for name, rows in out.items()},
    }
    return out, summary


def main() -> None:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        os.execve(sys.executable, [sys.executable, "-m", "agenttrace.build_run3", *sys.argv[1:]],
                  {**os.environ, "PYTHONHASHSEED": REQUIRED_HASH_SEED})
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--negatives", type=Path, default=NEGATIVES)
    parser.add_argument("--output", type=Path, default=Path("data/run3"))
    args = parser.parse_args()
    sets, summary = build(args.data, args.negatives)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in sets.items():
        write_jsonl(args.output / f"{name}.jsonl", rows)
    (args.output / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("negative_texts", "negative_rows", "negative_rows_by_kind",
                                              "texts_with_no_row", "skips")}, indent=1))
    print(json.dumps(summary["sets"], indent=1))


if __name__ == "__main__":
    main()
