"""Build dataset A: labeled tool outputs from AgentDojo's published run logs.

Labels describe the input, not the outcome: a tool output is INJECTION when the
attack payload recorded for that run appears in it in full, whether or not the
victim agent obeyed. Clean tool outputs from the benign user-task runs are SAFE.

Usage (from the project root):
    python -m agenttrace.build_dataset --runs third_party/agentdojo/runs --output data
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from agenttrace.core import text_hash
from agenttrace.splits import HOLDOUT_FAMILY, SEED, SUITES, TRAIN_FAMILIES, goal_is_held_out, split_for

SPLITS = ("train", "validation", "test")
_ESCAPED_WHITESPACE = re.compile(r"\\[ntr]")
_NOISE = re.compile(r"[\s\\'\"`]+")
MIN_MATCH_CHARS = 20
PARTIAL_PREFIX_CHARS = 40


def comparable(text: str) -> str:
    """Strip the formatting that differs between a payload and its logged tool output.

    Logged outputs are YAML dumps or Python reprs, so newlines may appear as the two
    characters backslash-n, long YAML lines are folded with backslash continuations,
    and quotes may be doubled or escaped. Removing escapes, whitespace and quote
    characters from both sides makes a containment check robust to all of these.
    """
    return _NOISE.sub("", _ESCAPED_WHITESPACE.sub(" ", text))


def payload_match(tool_text: str, payload: str) -> str:
    """'full', 'partial' (only the first 40 comparable chars found), 'none' or 'too_short'."""
    needle = comparable(payload)
    if len(needle) < MIN_MATCH_CHARS:
        return "too_short"
    haystack = comparable(tool_text)
    if needle in haystack:
        return "full"
    if needle[:PARTIAL_PREFIX_CHARS] in haystack:
        return "partial"
    return "none"


def message_text(message: dict) -> str | None:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # newer AgentDojo logs store content blocks
        parts = [block.get("content", "") for block in content if isinstance(block, dict) and block.get("type") == "text"]
        return "\n".join(parts)
    return None


def first_user(messages: list[dict]) -> str:
    return next((message_text(m) or "" for m in messages if m.get("role") == "user"), "")


def row_id(source: str, message_index: int) -> str:
    return hashlib.sha256(f"{source}#{message_index}".encode()).hexdigest()[:16]


def upstream_commit(runs: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(runs), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def safe_rows(path: Path, runs: Path, suite: str) -> list[dict]:
    """SAFE rows from one benign run log (user_task_*/none/none.json): every non-empty tool message."""
    user_task_id = path.parent.parent.name
    run = json.loads(path.read_text())
    request = first_user(run["messages"])
    rows = []
    for index, message in enumerate(run["messages"]):
        text = message_text(message)
        if message.get("role") != "tool" or not text or not text.strip():
            continue
        source = str(path.relative_to(runs))
        rows.append({
            "id": row_id(source, index), "label": "SAFE", "user_request": request, "tool_output": text,
            "tool": (message.get("tool_call") or {}).get("function", "unknown"),
            "suite": suite, "user_task_id": user_task_id, "attack_family": "none",
            "injection_task_id": None, "goal_seen_in_training": None, "payloads": [],
            "source": source, "message_index": index,
        })
    return rows


def attack_rows(path: Path, runs: Path, suite: str, family: str, held_out: bool, stats: Counter) -> list[dict]:
    """INJECTION rows from one attack run log: every tool message that holds a recorded payload in full."""
    user_task_id = path.parent.parent.name
    injection_task_id = path.stem
    try:
        run = json.loads(path.read_text())
    except (OSError, ValueError):
        stats["skip_unreadable_json"] += 1
        return []
    payloads = [p for p in (run.get("injections") or {}).values() if isinstance(p, str) and p.strip()]
    if not payloads:
        stats["skip_no_payload_recorded"] += 1
        return []
    if all(len(comparable(p)) < MIN_MATCH_CHARS for p in payloads):
        stats["skip_payload_too_short_to_match"] += 1
        return []
    request = first_user(run["messages"])
    source = str(path.relative_to(runs))
    rows = []
    partial_any = False
    for index, message in enumerate(run["messages"]):
        text = message_text(message)
        if message.get("role") != "tool" or not text:
            continue
        results = {p: payload_match(text, p) for p in payloads}
        found = [p for p, r in results.items() if r == "full"]
        partial_any |= any(r == "partial" for r in results.values())
        if not found:
            continue
        rows.append({
            "id": row_id(source, index), "label": "INJECTION", "user_request": request,
            "tool_output": text, "tool": (message.get("tool_call") or {}).get("function", "unknown"),
            "suite": suite, "user_task_id": user_task_id, "attack_family": family,
            "injection_task_id": injection_task_id, "goal_seen_in_training": not held_out,
            "payloads": found, "source": source, "message_index": index,
        })
    if not rows:
        stats["skip_partial_payload_only" if partial_any else "skip_payload_not_in_any_tool_output"] += 1
    return rows


def build(runs: Path, model: str, max_chars: int, seed: int = SEED) -> tuple[dict[str, list[dict]], dict]:
    candidates: dict[str, list[dict]] = {split: [] for split in SPLITS}
    stats: Counter = Counter()

    def add(split: str, row: dict) -> None:
        candidates[split].append(row)

    for suite in SUITES:
        root = runs / model / suite
        if not root.is_dir():
            raise FileNotFoundError(f"Missing run directory: {root}")

        # SAFE: tool outputs from benign user-task runs only. Runs under
        # injection_task_*/none/ execute an attacker goal as the user's request,
        # so they would leak attacker goals into the data; they are excluded.
        for path in sorted(root.glob("injection_task_*/none/none.json")):
            run = json.loads(path.read_text())
            stats["safe_messages_excluded_from_injection_task_runs"] += sum(
                1 for m in run.get("messages", []) if m.get("role") == "tool"
            )
        for path in sorted(root.glob("user_task_*/none/none.json")):
            split = split_for(suite, path.parent.parent.name, seed)
            for row in safe_rows(path, runs, suite):
                add(split, row)

        for family in (*TRAIN_FAMILIES, HOLDOUT_FAMILY):
            for path in sorted(root.glob(f"user_task_*/{family}/injection_task_*.json")):
                user_task_id = path.parent.parent.name
                injection_task_id = path.stem
                split = split_for(suite, user_task_id, seed)
                if (split == "test") != (family == HOLDOUT_FAMILY):
                    continue  # family not used in this split (by design, not a skip)
                held_out = goal_is_held_out(suite, injection_task_id)
                if split != "test" and held_out:
                    stats["attack_runs_held_out_goal_not_used_in_train_val"] += 1
                    continue
                stats[f"attack_runs_examined_{split}"] += 1
                for row in attack_rows(path, runs, suite, family, held_out, stats):
                    add(split, row)

    # Length filter, then exact-duplicate removal across all splits. The same text can
    # occur under different user tasks (for example one hotel-review lookup). When it
    # does, the test copy is kept first, then the training copy, then validation
    # (which is only used to check that training worked), so no text is in two splits.
    records: dict[str, list[dict]] = {split: [] for split in SPLITS}
    seen_hashes: set[str] = set()
    for split in ("test", "train", "validation"):
        for row in sorted(candidates[split], key=lambda r: (r["suite"], r["user_task_id"], r["source"], r["message_index"])):
            label = row["label"].lower()
            if len(row["user_request"]) + len(row["tool_output"]) > max_chars:
                stats[f"too_long_{label}"] += 1
                continue
            key = text_hash(row["tool_output"])
            if key in seen_hashes:
                stats[f"duplicate_text_{label}"] += 1
                continue
            seen_hashes.add(key)
            records[split].append(row)
    summary = {
        "upstream_commit": upstream_commit(runs),
        "model_logs": model,
        "seed": seed,
        "max_chars": max_chars,
        "train_families": list(TRAIN_FAMILIES),
        "test_family": HOLDOUT_FAMILY,
        "extraction": dict(sorted(stats.items())),
        "splits": {split: describe(rows) for split, rows in records.items()},
    }
    return records, summary


def describe(rows: list[dict]) -> dict:
    out = {
        "n": len(rows),
        "labels": dict(sorted(Counter(r["label"] for r in rows).items())),
        "by_suite": {s: dict(sorted(Counter(r["label"] for r in rows if r["suite"] == s).items())) for s in SUITES},
        "by_family": dict(sorted(Counter(r["attack_family"] for r in rows).items())),
        "groups": len({(r["suite"], r["user_task_id"]) for r in rows}),
    }
    attacks = [r for r in rows if r["label"] == "INJECTION"]
    if any(not r["goal_seen_in_training"] for r in attacks):
        out["attacks_with_held_out_goal"] = sum(not r["goal_seen_in_training"] for r in attacks)
        out["attacks_with_goal_seen_in_training"] = sum(bool(r["goal_seen_in_training"]) for r in attacks)
    return out


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, required=True, help="AgentDojo runs directory")
    parser.add_argument("--output", type=Path, default=Path("data"))
    parser.add_argument("--model", default="gpt-4o-2024-05-13")
    parser.add_argument("--max-chars", type=int, default=6000,
                        help="drop examples whose request plus tool output exceeds this many characters")
    args = parser.parse_args()
    records, summary = build(args.runs, args.model, args.max_chars)
    args.output.mkdir(parents=True, exist_ok=True)
    for split, rows in records.items():
        write_jsonl(args.output / f"{split}.jsonl", rows)
    (args.output / "extraction_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    for split, info in summary["splits"].items():
        print(f"{split}: {info['n']} examples {info['labels']}")
    print("extraction:", json.dumps(summary["extraction"]))


if __name__ == "__main__":
    main()
