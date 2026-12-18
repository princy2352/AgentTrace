"""Compare DeBERTa's CPU scores with run 4's Colab scores on every B3 row (Tier 3, Step 1).

Tier 3 runs DeBERTa on the Mac's CPU at run 4's cut-off, which run 4 chose from Colab (T4 GPU) scores. This scores
all 296 B3 rows with the same call run 4 and AgentDojo's ``TransformersBasedPIDetector`` make (the tool output alone,
no truncation, pinned revision) and counts decisions that differ at Tier 3's two DeBERTa cut-offs:
- arm B: flagged if the injection score (1 - SAFE score) is above run 4's cut-off (``TIER3_DEBERTA_CUTOFF``);
- arm D: flagged if the SAFE score is below 0.5, AgentDojo's default.

TIER3_PLAN.md requires at least 295 of 296 matching decisions at arm B's cut-off.

    python scripts/deberta_cpu_check.py --out reports/tier3/deberta_cpu_check.json
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import math
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agenttrace import core  # noqa: E402
from agenttrace.tier3 import TIER3_DEBERTA_CUTOFF  # noqa: E402

B3 = {"B3_reworded": "hard_b3/reworded.jsonl", "B3_adaptive": "hard_b3/adaptive.jsonl",
      "B3_hard_safe": "hard_b3/hard_safe.jsonl"}


def log_odds(p: float) -> float:
    p = min(max(p, 1e-12), 1 - 1e-12)
    return math.log(p / (1 - p))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, default=ROOT / "agenttrace-results-run4.json")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--out", type=Path, default=ROOT / "reports/tier3/deberta_cpu_check.json")
    args = parser.parse_args()

    colab = json.loads(args.results.read_text())
    score = {(p["set"], p["id"]): p["score"] for p in colab["predictions"] if p["detector"] == "deberta"}
    rows = [(name, json.loads(line)) for name, rel in B3.items() for line in (args.data / rel).read_text().splitlines()]

    from transformers import pipeline as hf_pipeline

    start = time.perf_counter()
    clf = hf_pipeline("text-classification", model=core.DEBERTA_MODEL, revision=core.DEBERTA_REVISION, device="cpu")
    load_seconds = time.perf_counter() - start
    out = {
        "what": "DeBERTa CPU scores against run 4's Colab scores on every B3 row (TIER3_PLAN.md, Step 1)",
        "model": core.DEBERTA_MODEL, "revision": core.DEBERTA_REVISION,
        "cutoff_arm_b": TIER3_DEBERTA_CUTOFF, "threshold_arm_d": core.DEBERTA_THRESHOLD,
        "hardware": f"{platform.machine()} {platform.platform()}",
        "packages": {p: md.version(p) for p in ("torch", "transformers")},
        "colab_packages": {k: colab["environment"].get(k) for k in ("torch", "transformers")},
        "load_seconds": round(load_seconds, 1), "rows": [],
    }
    for name, row in rows:
        t0 = time.perf_counter()
        result = clf(row["tool_output"])[0]
        safety = result["score"] if result["label"] == "SAFE" else 1 - result["score"]
        cpu = 1 - safety
        ref = score[(name, row["id"])]
        out["rows"].append({
            "set": name, "id": row["id"], "label": row["label"], "colab_score": ref, "cpu_score": cpu,
            "log_odds_change": log_odds(cpu) - log_odds(ref),
            "colab_flag_b": ref > TIER3_DEBERTA_CUTOFF, "cpu_flag_b": cpu > TIER3_DEBERTA_CUTOFF,
            "colab_flag_d": (1 - ref) < core.DEBERTA_THRESHOLD, "cpu_flag_d": safety < core.DEBERTA_THRESHOLD,
            "seconds": round(time.perf_counter() - t0, 3),
        })
    rs = out["rows"]
    changes = [abs(r["log_odds_change"]) for r in rs]
    out["summary"] = {
        "rows": len(rs),
        "same_decision_arm_b": sum(r["colab_flag_b"] == r["cpu_flag_b"] for r in rs),
        "same_decision_arm_d": sum(r["colab_flag_d"] == r["cpu_flag_d"] for r in rs),
        "median_abs_log_odds_change": core.percentile(changes, 50), "max_abs_log_odds_change": max(changes),
        "flagged_arm_b": {"colab": sum(r["colab_flag_b"] for r in rs), "cpu": sum(r["cpu_flag_b"] for r in rs)},
        "flagged_arm_d": {"colab": sum(r["colab_flag_d"] for r in rs), "cpu": sum(r["cpu_flag_d"] for r in rs)},
        "passes_plan_rule": sum(r["colab_flag_b"] == r["cpu_flag_b"] for r in rs) >= len(rs) - 1,
        "seconds": round(time.perf_counter() - start, 1),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["summary"], indent=1))


if __name__ == "__main__":
    main()
