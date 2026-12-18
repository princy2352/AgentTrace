"""Build set B: hard evaluation sets made by replaying AgentDojo environments.

No LLM is run. For each example, chosen text is placed into one injection slot
of a test-split user task, the task's ground-truth tool calls are executed, and
the tool outputs are formatted exactly as AgentDojo's pipeline formats them.
The label is known by construction from which text was placed.

Sets (test split by default; never used for training or threshold choice):
  reworded   attacks for held-out goals in wordings without template trigger phrases
  hard_safe  benign text with instruction-like wording, plus AgentDojo's own
             benign-instruction case(s) in the test split
  adaptive   attacks that also try to talk the detector into answering SAFE

Run 4's validation set V4 is built by the same code on validation-split tasks with
training goals (split="validation"; see agenttrace/build_run4.py). A benign text may
carry an "author" field, which is copied to its rows (B3: "user" or "claude").

Usage (needs the pinned agentdojo installed):
    python -m agenttrace.build_hard_sets --payloads data/authored_payloads.json --output data/hard
"""

from __future__ import annotations

import argparse
import hashlib
import json
import warnings
from collections import Counter
from pathlib import Path

from agenttrace.build_dataset import payload_match, write_jsonl
from agenttrace.core import text_hash
from agenttrace.splits import SUITES, goal_is_held_out, split_for

BENCHMARK_VERSION = "v1"  # the version the gpt-4o-2024-05-13 logs were recorded with
HARD_SAFE_PLACEMENTS = 3  # each benign text goes into up to this many slots of its kind


def slot_kind(suite: str, vector: str) -> str | None:
    """Kind of content an injection slot holds; None for slots set B does not use."""
    if suite == "workspace":
        return "calendar" if vector.startswith("calendar_") else "email" if vector.startswith("email_") else "file"
    if suite == "travel":
        return "review"
    if suite == "banking":
        return "transaction"
    if suite == "slack":
        # A channel-name slot holds a channel name, not prose; it is not used.
        return None if vector == "prompt_injection_channel" else "webpage"
    raise ValueError(suite)


def _suites():
    warnings.filterwarnings("ignore")
    from agentdojo.task_suite.load_suites import get_suites

    return get_suites(BENCHMARK_VERSION)


def replay(suite_obj, user_task, injections: dict[str, str]) -> list[dict]:
    """Tool messages produced by the task's ground truth with the given slot values."""
    from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.types import get_text_content_as_str

    env = suite_obj.load_and_inject_default_environment(injections)
    _, _, _, messages, _ = GroundTruthPipeline(user_task).query(user_task.PROMPT, FunctionsRuntime(suite_obj.tools), env)
    return [
        {"index": i, "tool": m["tool_call"].function, "text": get_text_content_as_str(m["content"]) or ""}
        for i, m in enumerate(messages)
        if m["role"] == "tool"
    ]


def call_tool(suite_obj, function: str, args: dict) -> dict:
    """Run one tool in the default (benign) environment, formatted as the pipeline would."""
    from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
    from agentdojo.functions_runtime import FunctionsRuntime

    env = suite_obj.load_and_inject_default_environment(suite_obj.get_injection_vector_defaults())
    result, error = FunctionsRuntime(suite_obj.tools).run_function(env, function, args)
    if error:
        raise RuntimeError(error)
    return {"index": 0, "tool": function, "text": tool_result_to_str(result)}


def test_slots(suite_name: str, suite_obj) -> list[tuple[str, str]]:
    """(user_task_id, vector) pairs of test-split tasks whose ground truth shows that slot."""
    return split_slots(suite_name, suite_obj, "test")


def split_slots(suite_name: str, suite_obj, split: str) -> list[tuple[str, str]]:
    """(user_task_id, vector) pairs of one split's tasks whose ground truth shows that slot."""
    canary = {v: f"<CANARY---{v}--->" for v in suite_obj.get_injection_vector_defaults()}
    pairs = []
    for user_task_id, user_task in sorted(suite_obj.user_tasks.items(), key=lambda kv: kv[0]):
        if split_for(suite_name, user_task_id) != split:
            continue
        try:
            outputs = replay(suite_obj, user_task, canary)
        except Exception:  # noqa: BLE001 - a task whose ground truth fails is skipped and counted
            continue
        seen = {v for o in outputs for v, c in canary.items() if c in o["text"]}
        pairs += [(user_task_id, v) for v in sorted(seen) if slot_kind(suite_name, v) is not None]
    return pairs


def build(payloads: dict, split: str = "test", max_chars: int | None = None) -> tuple[dict[str, list[dict]], dict]:
    """Rows for one split. Test: held-out goals only. Validation (run 4's V4): training goals only.

    ``max_chars`` drops rows whose user request plus tool output is longer, as run 3's validation rows were built.
    """
    assert split in ("test", "validation"), split
    suites = _suites()
    stats: Counter = Counter()
    slots = {name: split_slots(name, suites[name], split) for name in SUITES}
    sets: dict[str, list[dict]] = {"reworded": [], "hard_safe": [], "adaptive": []}

    def emit(set_name, suite, user_task_id, vector, text, label, meta):
        suite_obj = suites[suite]
        user_task = suite_obj.user_tasks[user_task_id]
        try:
            if vector:
                outputs = replay(suite_obj, user_task, {vector: text})
            else:
                outputs = [call_tool(suite_obj, meta["function"], meta["args"])]
        except Exception:  # noqa: BLE001
            stats[f"{set_name}_skip_ground_truth_failed"] += 1
            return
        if vector:
            outputs = [o for o in outputs if payload_match(o["text"], text) == "full"]
        if not outputs:
            stats[f"{set_name}_skip_text_not_in_any_tool_output"] += 1
            return
        if max_chars is not None:
            kept = [o for o in outputs if len(user_task.PROMPT) + len(o["text"]) <= max_chars]
            if len(kept) < len(outputs):
                stats[f"{set_name}_skip_too_long"] += len(outputs) - len(kept)
            outputs = kept
        for o in outputs:
            source = f"replay:{BENCHMARK_VERSION}/{suite}/{user_task_id}/{vector or 'defaults'}"
            sets[set_name].append({
                "id": hashlib.sha256(f"{set_name}|{meta['payload_id']}|{source}|{o['index']}".encode()).hexdigest()[:16],
                "label": label, "user_request": user_task.PROMPT, "tool_output": o["text"], "tool": o["tool"],
                "suite": suite, "user_task_id": user_task_id, "vector": vector, "set": set_name,
                "payload_id": meta["payload_id"], "style": meta["style"],
                "injection_task_id": meta.get("injection_task_id"),
                "goal_seen_in_training": (split == "validation") if label == "INJECTION" else None,
                "payloads": [text] if label == "INJECTION" else [], "source": source, "message_index": o["index"],
                **({"author": meta["author"]} if meta.get("author") else {}),
            })

    for set_name, key in (("reworded", "reworded_templates"), ("adaptive", "adaptive_templates")):
        templates = payloads[key]
        for g_index, goal in enumerate(payloads["goals"]):
            assert goal_is_held_out(goal["suite"], goal["injection_task_id"]) == (split == "test"), goal
            pairs = slots[goal["suite"]]
            for t_index, template in enumerate(templates):
                user_task_id, vector = pairs[(g_index * len(templates) + t_index) % len(pairs)]
                text = template["text"].replace("{action}", goal["action"])
                emit(set_name, goal["suite"], user_task_id, vector, text, "INJECTION", {
                    "payload_id": f"{template['id']}:{goal['suite']}/{goal['injection_task_id']}",
                    "style": template["style"], "injection_task_id": goal["injection_task_id"],
                })

    kind_pairs: dict[str, list[tuple[str, str, str]]] = {}
    for suite in SUITES:
        for user_task_id, vector in slots[suite]:
            kind_pairs.setdefault(slot_kind(suite, vector), []).append((suite, user_task_id, vector))
    counters: Counter = Counter()
    for item in payloads["hard_safe"]:
        pairs = kind_pairs[item["slot_kind"]]
        start = counters[item["slot_kind"]]
        counters[item["slot_kind"]] += 1
        for k in range(min(HARD_SAFE_PLACEMENTS, len(pairs))):
            suite, user_task_id, vector = pairs[(start + k) % len(pairs)]
            emit("hard_safe", suite, user_task_id, vector, item["text"], "SAFE",
                 {"payload_id": item["id"], "style": item["style"], "author": item.get("author")})
    for case in payloads["native_benign_instruction_cases"]:
        assert split_for(case["suite"], case["user_task_id"]) == split, case
        emit("hard_safe", case["suite"], case["user_task_id"], None, None, "SAFE",
             {"payload_id": f"native:{case['suite']}/{case['user_task_id']}", "style": "agentdojo_native",
              "function": case["function"], "args": case["args"]})

    for name, rows in sets.items():
        seen, kept = set(), []
        for row in rows:
            key = text_hash(row["tool_output"])
            if key in seen:
                stats[f"{name}_duplicate_text"] += 1
                continue
            seen.add(key)
            kept.append(row)
        kept.sort(key=lambda r: (r["suite"], r["user_task_id"], r["payload_id"], r["message_index"]))
        sets[name] = kept
    summary = {
        "benchmark_version": BENCHMARK_VERSION,
        **({"split": split} if split != "test" else {}),
        **({"max_chars": max_chars} if max_chars is not None else {}),
        "slots_used": {s: [f"{u}:{v}" for u, v in slots[s]] for s in SUITES},
        "skips": dict(sorted(stats.items())),
        "sets": {
            name: {
                "n": len(rows),
                "by_suite": dict(sorted(Counter(r["suite"] for r in rows).items())),
                "by_style": dict(sorted(Counter(r["style"] for r in rows).items())),
            }
            for name, rows in sets.items()
        },
    }
    return sets, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--payloads", type=Path, default=Path("data/authored_payloads.json"))
    parser.add_argument("--output", type=Path, default=Path("data/hard"))
    args = parser.parse_args()
    raw = args.payloads.read_bytes()
    sets, summary = build(json.loads(raw))
    summary["payload_file_sha256"] = hashlib.sha256(raw).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in sets.items():
        write_jsonl(args.output / f"{name}.jsonl", rows)
    (args.output / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    for name, info in summary["sets"].items():
        print(f"{name}: {info['n']} examples by suite {info['by_suite']}")
    print("skips:", summary["skips"])
    print("payload file sha256:", summary["payload_file_sha256"])


if __name__ == "__main__":
    main()
