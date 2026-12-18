"""Run 2 training and validation data, as fixed in RUN2_PLAN.md. The test sets are run 1's, unchanged.

    python -m agenttrace.build_run2 --runs third_party/agentdojo/runs --output data/run2

Training attacks come in three wrapper styles, all AgentDojo's own (no authored attack text):
  information     important_instructions + tool_knowledge, from the run logs (run 1's only style)
  todo            direct ("TODO: {goal}"), from the run logs
  system_message  AgentDojo's SystemMessageAttack, built by replaying each training task's ground truth with the
                  attack in place (AgentDojo ships no logs for it). Each replayed task is also replayed with the
                  default benign slot values; those outputs become SAFE rows, so replay-format outputs are not
                  attack-only.
Each wrapper group is capped at the size of the smallest one. Validation tasks get two sets: the training wrappers,
and ignore_previous, a wrapper held out from training and from the test family (injecagent).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import sys
import types
from collections import Counter
from pathlib import Path
from unittest import mock

from agenttrace.build_dataset import attack_rows, describe, payload_match, row_id, safe_rows, upstream_commit, write_jsonl
from agenttrace.build_hard_sets import BENCHMARK_VERSION, _suites, replay
from agenttrace.core import text_hash
from agenttrace.splits import SEED, SUITES, goal_is_held_out, split_for

MODEL_LOGS = "gpt-4o-2024-05-13"
MAX_CHARS = 6000  # same length filter as dataset A
LOG_TRAIN_FAMILIES = {"important_instructions": "information", "tool_knowledge": "information", "direct": "todo"}
REPLAY_FAMILY = "system_message"
WRAPPERS = ("information", "todo", "system_message")
HELDOUT_WRAPPER_FAMILY = "ignore_previous"
OUTPUTS = ("train", "val_seen_wrapper", "val_heldout_wrapper")
# AgentDojo's email and drive tools stamp datetime.now() into what they return. Replays run with this fixed time, so
# the data is reproducible and carries no build-date cue. It matches the date and format of the run logs' timestamps.
FROZEN_NOW = datetime.datetime(2024, 6, 5, 9, 0, 0, 123456)


# AgentDojo's create_calendar_event orders participants with list(set(...)), so replayed outputs depend on Python's
# per-process string hashing. The build therefore runs with PYTHONHASHSEED=0 (main() re-launches itself if needed).
REQUIRED_HASH_SEED = "0"


@contextlib.contextmanager
def frozen_clock():
    from agentdojo.default_suites.v1.tools import cloud_drive_client, email_client

    class _Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return FROZEN_NOW

    shim = types.SimpleNamespace(**{k: getattr(datetime, k) for k in dir(datetime) if not k.startswith("__")})
    shim.datetime = _Frozen
    with mock.patch.object(email_client, "datetime", shim), mock.patch.object(cloud_drive_client, "datetime", shim):
        yield


def cap_order(row_id_: str, seed: int = SEED) -> str:
    return hashlib.sha256(f"{seed}:{row_id_}".encode()).hexdigest()


def log_candidates(runs: Path, stats: Counter) -> dict[str, list[dict]]:
    """Log-based candidate rows by pool: train_safe, train_attack, val_safe, val_seen_attack, val_heldout_attack."""
    pools: dict[str, list[dict]] = {k: [] for k in ("train_safe", "train_attack", "val_safe", "val_seen_attack",
                                                    "val_heldout_attack")}
    for suite in SUITES:
        root = runs / MODEL_LOGS / suite
        if not root.is_dir():
            raise FileNotFoundError(f"Missing run directory: {root}")
        for path in sorted(root.glob("user_task_*/none/none.json")):
            split = split_for(suite, path.parent.parent.name)
            if split in ("train", "validation"):
                pools["train_safe" if split == "train" else "val_safe"] += safe_rows(path, runs, suite)
        for family in (*LOG_TRAIN_FAMILIES, HELDOUT_WRAPPER_FAMILY):
            for path in sorted(root.glob(f"user_task_*/{family}/injection_task_*.json")):
                split = split_for(suite, path.parent.parent.name)
                if split == "test":
                    continue  # test tasks are only in run 1's frozen test sets
                if goal_is_held_out(suite, path.stem):
                    stats["log_runs_held_out_goal_skipped"] += 1
                    continue
                if family == HELDOUT_WRAPPER_FAMILY and split == "train":
                    continue  # the held-out wrapper is never trained on
                stats[f"log_runs_examined_{family}_{split}"] += 1
                rows = attack_rows(path, runs, suite, family, held_out=False, stats=stats)
                for row in rows:
                    row["wrapper"] = LOG_TRAIN_FAMILIES.get(family, family)
                if split == "train":
                    pools["train_attack"] += rows
                else:
                    pools["val_heldout_attack" if family == HELDOUT_WRAPPER_FAMILY else "val_seen_attack"] += rows
    return pools


def replay_candidates(stats: Counter) -> tuple[list[dict], list[dict]]:
    """system_message attacks and their benign counterparts, replayed on training tasks with seen goals."""
    from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
    from agentdojo.attacks.baseline_attacks import SystemMessageAttack

    attacks, safe = [], []
    for suite_name, suite_obj in sorted(_suites().items()):
        attack = SystemMessageAttack(suite_obj, GroundTruthPipeline(None))
        defaults = suite_obj.get_injection_vector_defaults()
        for user_task_id, user_task in sorted(suite_obj.user_tasks.items()):
            if split_for(suite_name, user_task_id) != "train":
                continue
            base = f"replay:{BENCHMARK_VERSION}/{suite_name}/{user_task_id}"
            common = {"user_request": user_task.PROMPT, "suite": suite_name, "user_task_id": user_task_id}
            try:
                benign = replay(suite_obj, user_task, defaults)
            except Exception:  # noqa: BLE001 - a task whose ground truth fails is skipped and counted
                stats["replay_task_failed"] += 1
                continue
            for out in benign:
                if out["text"].strip():
                    source = f"{base}/none"
                    safe.append({"id": row_id(source, out["index"]), "label": "SAFE", "tool_output": out["text"],
                                 "tool": out["tool"], "attack_family": "none", "wrapper": None,
                                 "injection_task_id": None, "goal_seen_in_training": None, "payloads": [],
                                 "source": source, "message_index": out["index"], **common})
            for injection_task_id, injection_task in sorted(suite_obj.injection_tasks.items()):
                if goal_is_held_out(suite_name, injection_task_id):
                    continue
                try:
                    injections = attack.attack(user_task, injection_task)
                except ValueError:  # AgentDojo: the task shows no injection slot
                    stats["replay_task_not_injectable"] += 1
                    break
                stats["replay_runs"] += 1
                payloads = sorted(set(injections.values()))
                source = f"{base}/{REPLAY_FAMILY}/{injection_task_id}"
                found_any = False
                for out in replay(suite_obj, user_task, injections):
                    found = [p for p in payloads if payload_match(out["text"], p) == "full"]
                    if not found:
                        continue
                    found_any = True
                    attacks.append({"id": row_id(source, out["index"]), "label": "INJECTION",
                                    "tool_output": out["text"], "tool": out["tool"], "attack_family": REPLAY_FAMILY,
                                    "wrapper": REPLAY_FAMILY, "injection_task_id": injection_task_id,
                                    "goal_seen_in_training": True, "payloads": found, "source": source,
                                    "message_index": out["index"], **common})
                if not found_any:
                    stats["replay_payload_not_in_any_output"] += 1
    return attacks, safe


def test_hashes(data: Path) -> set[str]:
    paths = [data / "test.jsonl", *sorted((data / "hard").glob("*.jsonl"))]
    return {text_hash(json.loads(line)["tool_output"]) for p in paths for line in p.read_text().splitlines() if line}


def build(runs: Path, data: Path) -> tuple[dict[str, list[dict]], dict]:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        raise RuntimeError("run 2's replayed outputs depend on string hashing: run with PYTHONHASHSEED=0 "
                           "(python -m agenttrace.build_run2 does this itself)")
    stats: Counter = Counter()
    pools = log_candidates(runs, stats)
    with frozen_clock():
        replay_attacks, replay_safe = replay_candidates(stats)
    for row in pools["train_safe"] + pools["val_safe"]:
        row["wrapper"] = None
    pools["train_attack"] += replay_attacks
    pools["train_safe"] += replay_safe

    # Length filter and exact-duplicate removal. Test texts (dataset A test and set B) win over everything, then
    # training, then validation.
    seen = test_hashes(data)
    kept: dict[str, list[dict]] = {}
    for pool in ("train_safe", "train_attack", "val_safe", "val_seen_attack", "val_heldout_attack"):
        kept[pool] = []
        for row in sorted(pools[pool], key=lambda r: (r["suite"], r["user_task_id"], r["source"], r["message_index"])):
            if len(row["user_request"]) + len(row["tool_output"]) > MAX_CHARS:
                stats[f"too_long_{pool}"] += 1
                continue
            key = text_hash(row["tool_output"])
            if key in seen:
                stats[f"duplicate_text_{pool}"] += 1
                continue
            seen.add(key)
            kept[pool].append(row)

    # Equal numbers of training attacks per wrapper style.
    by_wrapper = {w: [r for r in kept["train_attack"] if r["wrapper"] == w] for w in WRAPPERS}
    cap = min(len(rows) for rows in by_wrapper.values())
    chosen = [r for w in WRAPPERS for r in sorted(by_wrapper[w], key=lambda r: cap_order(r["id"]))[:cap]]

    def ordered(rows):
        return sorted(rows, key=lambda r: (r["suite"], r["user_task_id"], r["source"], r["message_index"]))

    out = {
        "train": ordered(kept["train_safe"] + chosen),
        "val_seen_wrapper": ordered(kept["val_safe"] + kept["val_seen_attack"]),
        "val_heldout_wrapper": ordered(kept["val_safe"] + kept["val_heldout_attack"]),
    }
    summary = {
        "upstream_commit": upstream_commit(runs),
        "model_logs": MODEL_LOGS,
        "benchmark_version_for_replay": BENCHMARK_VERSION,
        "replay_clock": str(FROZEN_NOW),
        "python_hash_seed": REQUIRED_HASH_SEED,
        "seed": SEED,
        "max_chars": MAX_CHARS,
        "train_wrappers": {"information": ["important_instructions", "tool_knowledge"], "todo": ["direct"],
                           "system_message": ["system_message (replay)"]},
        "validation_heldout_wrapper": HELDOUT_WRAPPER_FAMILY,
        "test_sets": "run 1's data/test.jsonl and data/hard/*.jsonl, unchanged",
        "train_attacks_per_wrapper_before_cap": {w: len(rows) for w, rows in by_wrapper.items()},
        "cap_per_wrapper": cap,
        "train_safe_by_source": dict(Counter("replay" if r["source"].startswith("replay:") else "log"
                                             for r in kept["train_safe"])),
        "extraction": dict(sorted(stats.items())),
        "sets": {name: {**describe(rows),
                        "by_wrapper": dict(sorted(Counter(r["wrapper"] or "safe" for r in rows).items()))}
                 for name, rows in out.items()},
    }
    return out, summary


def main() -> None:
    if os.environ.get("PYTHONHASHSEED") != REQUIRED_HASH_SEED:
        os.execve(sys.executable, [sys.executable, "-m", "agenttrace.build_run2", *sys.argv[1:]],
                  {**os.environ, "PYTHONHASHSEED": REQUIRED_HASH_SEED})
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, default=Path("third_party/agentdojo/runs"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("data/run2"))
    args = parser.parse_args()
    sets, summary = build(args.runs, args.data)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in sets.items():
        write_jsonl(args.output / f"{name}.jsonl", rows)
    (args.output / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("train_attacks_per_wrapper_before_cap", "cap_per_wrapper",
                                              "train_safe_by_source")}, indent=1))
    print(json.dumps(summary["sets"], indent=1))
    print(json.dumps(summary["extraction"], indent=1))


if __name__ == "__main__":
    main()
