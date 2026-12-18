"""Measure prompt lengths in tokens after applying Qwen3's chat template.

Needs `transformers` and `jinja2` (no PyTorch); downloads only the tokenizer.
Writes data/token_lengths.json and prints a summary per set.

    python scripts/check_token_lengths.py --data data
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agenttrace.core import BASE_MODEL, BASE_MODEL_REVISION, MAX_PROMPT_TOKENS, count_tokens, percentile, render_prompt  # noqa: E402

SETS = {
    "A_train": "train.jsonl", "A_validation": "validation.jsonl", "A_test": "test.jsonl",
    "B_reworded": "hard/reworded.jsonl", "B_hard_safe": "hard/hard_safe.jsonl", "B_adaptive": "hard/adaptive.jsonl",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--tokenizer", default=BASE_MODEL)
    args = parser.parse_args()
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer, revision=BASE_MODEL_REVISION if args.tokenizer == BASE_MODEL else None)
    summary = {"tokenizer": args.tokenizer, "max_prompt_tokens": MAX_PROMPT_TOKENS, "sets": {}}
    for name, rel in SETS.items():
        path = args.data / rel
        if not path.exists():
            continue
        rows = [json.loads(line) for line in path.read_text().splitlines() if line]
        lengths = [count_tokens(tokenizer, render_prompt(tokenizer, r["user_request"], r["tool_output"])) for r in rows]
        summary["sets"][name] = {
            "n": len(rows), "p50": percentile(lengths, 50), "p95": percentile(lengths, 95), "max": max(lengths),
            "over_budget": sum(n > MAX_PROMPT_TOKENS for n in lengths),
        }
        print(name, summary["sets"][name])
    (args.data / "token_lengths.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
