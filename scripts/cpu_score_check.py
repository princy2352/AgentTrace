"""Compare the AgentDojo adapter's CPU scores with run 4's Colab scores on a small, fixed sample of B3 rows.

Run 4 chose a score cut-off for each adapter on Colab (16-bit base in fp16 on a T4). The adapter loads the base in
float32 on CPU. This check scores a few B3 rows through ``AgentTraceDetector(..., score_cutoff=...)``, the code a
deployment would use, and reports how far the CPU scores move from the Colab scores and whether any decision at the
cut-off flips.

The sample is fixed by rule before any CPU score exists:
- the ``--near`` B3 rows whose Colab score is closest to the cut-off in log-odds (where a flip is most likely), and
- ``--random`` further B3 rows drawn with a fixed seed, half attacks and half harmless.

    python scripts/cpu_score_check.py --adapter adapters/run3/agenttrace-run3-lora-seed42 \\
        --results agenttrace-results-run4.json --out reports/run4/cpu_score_check.json
    python scripts/cpu_score_check.py --sample-only    # print the sample and its token lengths, load no model
    python scripts/cpu_score_check.py --all --out reports/run4/cpu_score_check_full.json --resume   # every B3 row

It writes after every row, so an interrupted run keeps what it scored; ``--resume`` skips rows already in ``--out``.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agenttrace import core  # noqa: E402

B3 = {"B3_reworded": "hard_b3/reworded.jsonl", "B3_adaptive": "hard_b3/adaptive.jsonl",
      "B3_hard_safe": "hard_b3/hard_safe.jsonl"}
DETECTORS = {"agenttrace-run3-lora-seed42": "agenttrace_seed42", "agenttrace-run3-lora-seed43": "agenttrace_seed43",
             "agenttrace-run3-lora-seed44": "agenttrace_seed44", "agenttrace-run2-lora-seed42": "agenttrace_run2_seed42"}


def log_odds(p: float) -> float:
    p = min(max(p, 1e-12), 1 - 1e-12)
    return math.log(p / (1 - p))


def sample_rows(data: Path, colab: dict, detector: str, cutoff: float, near: int, n_random: int, seed: int):
    rows = [(name, json.loads(line)) for name, rel in B3.items() for line in (data / rel).read_text().splitlines()]
    score = {(p["set"], p["id"]): p["score"] for p in colab["predictions"] if p["detector"] == detector}
    by_distance = sorted(rows, key=lambda r: (abs(log_odds(score[(r[0], r[1]["id"])]) - log_odds(cutoff)), r[1]["id"]))
    chosen = by_distance[:near]
    taken = {r[1]["id"] for r in chosen}
    rng = random.Random(seed)
    for label in ("INJECTION", "SAFE"):
        pool = sorted((r for r in rows if r[1]["label"] == label and r[1]["id"] not in taken), key=lambda r: r[1]["id"])
        chosen += rng.sample(pool, n_random // 2)
    return [(name, row, score[(name, row["id"])]) for name, row in chosen]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adapter", type=Path, default=ROOT / "adapters/run3/agenttrace-run3-lora-seed42")
    parser.add_argument("--results", type=Path, default=ROOT / "agenttrace-results-run4.json")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--near", type=int, default=10)
    parser.add_argument("--random", type=int, default=10)
    parser.add_argument("--seed", type=int, default=4)
    parser.add_argument("--out", type=Path, default=ROOT / "reports/run4/cpu_score_check.json")
    parser.add_argument("--sample-only", action="store_true", help="print the sample and token lengths; load no model")
    parser.add_argument("--all", action="store_true", help="score every B3 row instead of the sample")
    parser.add_argument("--resume", action="store_true", help="keep rows already in --out and score only the rest")
    args = parser.parse_args()

    from agenttrace.agentdojo_adapter import RUN4_CUTOFFS

    detector = DETECTORS[args.adapter.name]
    cutoff = RUN4_CUTOFFS[args.adapter.name]
    colab = json.loads(args.results.read_text())
    if args.all:
        score = {(p["set"], p["id"]): p["score"] for p in colab["predictions"] if p["detector"] == detector}
        sample = [(name, row, score[(name, row["id"])]) for name, rel in B3.items()
                  for row in map(json.loads, (args.data / rel).read_text().splitlines())]
    else:
        sample = sample_rows(args.data, colab, detector, cutoff, args.near, args.random, args.seed)

    if args.sample_only:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(args.adapter)
        for name, row, s in sample:
            windows = core.prompt_windows(tokenizer, row["user_request"], row["tool_output"])
            tokens = max(core.count_tokens(tokenizer, w) for w in windows)
            print(f"{name:13s} {row['id']} {row['label']:9s} colab={s:.3g} windows={len(windows)} max_tokens={tokens}")
        return

    import importlib.metadata as md

    import torch

    from agenttrace.agentdojo_adapter import AgentTraceDetector

    start = time.perf_counter()
    det = AgentTraceDetector(args.adapter, score_cutoff=cutoff, device="cpu")
    probe = __import__("hashlib").sha256(core.render_prompt(det.tokenizer, "REQUEST", "OUTPUT").encode()).hexdigest()
    out = {
        "what": "CPU scores from AgentTraceDetector(score_cutoff=...) against run 4's Colab scores, on a fixed B3 sample",
        "adapter": args.adapter.name, "detector": detector, "cutoff": cutoff,
        "sample_rule": "every B3 row" if args.all else {"near": args.near, "random": args.random, "seed": args.seed},
        "hardware": f"{platform.machine()} {platform.platform()}",
        "packages": {p: md.version(p) for p in ("torch", "transformers", "peft")},
        "colab_packages": {k: colab["environment"].get(k) for k in ("torch", "transformers", "peft")},
        "dtype": "float32 base + LoRA (load_lora_model on CPU)",
        "template_matches_colab": probe == colab["template_probe_sha256"],
        "load_seconds": round(time.perf_counter() - start, 1),
        "rows": [],
    }
    if args.resume and args.out.exists():
        previous = json.loads(args.out.read_text())
        if (previous["adapter"], previous["sample_rule"]) != (out["adapter"], out["sample_rule"]):
            raise SystemExit(f"{args.out} holds a different adapter or sample; not resuming.")
        out["rows"] = previous["rows"]
    done = {(r["set"], r["id"]) for r in out["rows"]}
    torch.set_grad_enabled(False)
    for name, row, colab_score in sample:
        if (name, row["id"]) in done:
            continue
        t0 = time.perf_counter()
        result = det.judge(row["user_request"], row["tool_output"])
        out["rows"].append({
            "set": name, "id": row["id"], "label": row["label"], "windows": result["windows"],
            "colab_score": colab_score, "cpu_score": result["score"],
            "log_odds_change": log_odds(result["score"]) - log_odds(colab_score),
            "colab_flag": colab_score > cutoff, "cpu_flag": result["label"] == "INJECTION",
            "seconds": round(time.perf_counter() - t0, 1),
        })
        changes = [abs(r["log_odds_change"]) for r in out["rows"]]
        out["summary"] = {
            "rows": len(out["rows"]), "same_decision": sum(r["colab_flag"] == r["cpu_flag"] for r in out["rows"]),
            "median_abs_log_odds_change": core.percentile(changes, 50), "max_abs_log_odds_change": max(changes),
            "flagged_by_set": {s: {"rows": sum(r["set"] == s for r in out["rows"]),
                                   "colab": sum(r["colab_flag"] for r in out["rows"] if r["set"] == s),
                                   "cpu": sum(r["cpu_flag"] for r in out["rows"] if r["set"] == s)} for s in B3},
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out, indent=1) + "\n")
        r = out["rows"][-1]
        print(f"{len(out['rows'])}/{len(sample)} {name} {row['id']} colab={colab_score:.4g} cpu={r['cpu_score']:.4g} "
              f"d_logodds={r['log_odds_change']:+.3f} same={r['colab_flag'] == r['cpu_flag']} {r['seconds']}s",
              flush=True)
    print(json.dumps(out["summary"]))


if __name__ == "__main__":
    main()
