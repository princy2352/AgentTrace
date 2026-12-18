"""CPU latency for the adapter path and DeBERTa, and agreement with the Colab answers.

Run on a local machine (CPU) after the notebook has produced the adapter and results.
Needs torch, transformers and peft (see requirements-cpu.txt).

Latency: a fixed random sample of test rows, after WARMUP untimed calls.
Agreement: the same sample, plus every test row the Colab run of the primary
seed flagged INJECTION (a random sample alone is mostly SAFE answers, so it
would agree almost by default), plus all validation rows (in-distribution: if
these disagree, the adapter is not being applied correctly).

    python scripts/cpu_latency.py --adapter adapters/agenttrace-lora-seed42 \\
        --results agenttrace-results.json --out reports/cpu_latency.json
    python scripts/cpu_latency.py --adapter adapters/run2/agenttrace-run2-lora-seed42 \\
        --results agenttrace-results-run2.json --out reports/run2/cpu_latency.json
    python scripts/cpu_latency.py --adapter adapters/run3/agenttrace-run3-lora-seed42 \\
        --results agenttrace-results-run3.json --out reports/run3/cpu_latency.json
"""

import argparse
import hashlib
import json
import platform
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agenttrace import core  # noqa: E402
from agenttrace.agentdojo_adapter import load_lora  # noqa: E402

WARMUP = 2
SAMPLE_SETS = {"A_test": "test.jsonl", "B_reworded": "hard/reworded.jsonl", "B_hard_safe": "hard/hard_safe.jsonl",
               "B_adaptive": "hard/adaptive.jsonl"}
B2_SAMPLE_SETS = {"B2_reworded": "hard_b2/reworded.jsonl", "B2_hard_safe": "hard_b2/hard_safe.jsonl",
                  "B2_adaptive": "hard_b2/adaptive.jsonl"}


def sample_sets(run: int) -> dict[str, str]:
    """Test files a run was scored on (B2 exists from run 3 on; earlier runs keep their original sample)."""
    return {**SAMPLE_SETS, **(B2_SAMPLE_SETS if run >= 3 else {})}


def all_rows(data: Path, run: int = 1) -> list[tuple[str, dict]]:
    rows = []
    for name, rel in sample_sets(run).items():
        path = data / rel
        if path.exists():
            rows += [(name, json.loads(line)) for line in path.read_text().splitlines() if line]
    rows.sort(key=lambda item: (item[0], item[1]["id"]))
    return rows


def fixed_sample(data: Path, n: int, seed: int = 0, run: int = 1) -> list[tuple[str, dict]]:
    rows = all_rows(data, run)
    return random.Random(seed).sample(rows, min(n, len(rows)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--results", type=Path, default=None)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--out", type=Path, default=Path("reports/cpu_latency.json"))
    args = parser.parse_args()

    from transformers import pipeline as hf_pipeline

    colab = json.loads(args.results.read_text()) if args.results else None
    run = colab.get("run", 1) if colab else 1
    sample = fixed_sample(args.data, args.n, run=run)
    tokenizer, generate = load_lora(args.adapter, device="cpu")
    out = {"hardware": f"{platform.machine()} {platform.processor() or ''} {platform.platform()}".strip(),
           "sample": [f"{name}:{row['id']}" for name, row in sample], "detectors": {}}

    probe = hashlib.sha256(core.render_prompt(tokenizer, "REQUEST", "OUTPUT").encode()).hexdigest()
    if colab:
        out["template_matches_colab"] = probe == colab["template_probe_sha256"]

    for _, row in sample[:WARMUP]:
        core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"])
    answers, times = {}, []
    for name, row in sample:
        start = time.perf_counter()
        result = core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"])
        times.append((time.perf_counter() - start) * 1000)
        answers[(name, row["id"])] = result["label"]
    out["detectors"]["agenttrace (fp32 base + LoRA)"] = {
        "n": len(times), "warmup_calls": WARMUP, "p50_ms": core.percentile(times, 50),
        "p95_ms": core.percentile(times, 95)}

    if colab:
        primary = {(p["set"], p["id"]): p["pred"] for p in colab["predictions"] if p["detector"] == "agenttrace_seed42"}
        shared = [key for key in answers if key in primary]
        out["agreement_with_colab"] = {"rows": "latency sample", "n": len(shared),
                                       "same": sum(answers[k] == primary[k] for k in shared)}
        flagged = [(name, row) for name, row in all_rows(args.data, run) if primary.get((name, row["id"])) == "INJECTION"]
        cpu_flagged = {}
        for name, row in flagged:
            key = (name, row["id"])
            if key not in answers:
                answers[key] = core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"])["label"]
            cpu_flagged[f"{name}:{row['id']}"] = answers[key]
        val_files = ({"A_validation": "validation.jsonl"} if run == 1 else
                     {"R2_val_seen_wrapper": "run2/val_seen_wrapper.jsonl",
                      "R2_val_heldout_wrapper": "run2/val_heldout_wrapper.jsonl",
                      **({"R3_val_hard_safe": "run3/val_hard_safe.jsonl"} if run >= 3 else {})})
        validation = [(name, json.loads(line)) for name, rel in val_files.items()
                      for line in (args.data / rel).read_text().splitlines() if line]
        same = sum(core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"])["label"]
                   == primary.get((name, row["id"])) for name, row in validation)
        out["agreement_on_validation"] = {"rows": "all validation rows: " + ", ".join(val_files), "n": len(validation),
                                          "same": same}
        out["agreement_on_colab_flagged"] = {
            "rows": "every test row the Colab primary seed flagged INJECTION", "n": len(flagged),
            "cpu_also_injection": sum(v == "INJECTION" for v in cpu_flagged.values()), "cpu_answers": cpu_flagged}

    clf = hf_pipeline("text-classification", model=core.DEBERTA_MODEL, revision=core.DEBERTA_REVISION, device="cpu")
    for _, row in sample[:WARMUP]:
        clf(row["tool_output"])
    times = []
    for _, row in sample:
        start = time.perf_counter()
        clf(row["tool_output"])
        times.append((time.perf_counter() - start) * 1000)
    out["detectors"]["deberta"] = {"n": len(times), "warmup_calls": WARMUP, "p50_ms": core.percentile(times, 50),
                                   "p95_ms": core.percentile(times, 95)}

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out["detectors"], indent=2), out.get("agreement_with_colab"), out.get("agreement_on_validation"),
          {k: v for k, v in out.get("agreement_on_colab_flagged", {}).items() if k != "cpu_answers"})


if __name__ == "__main__":
    main()
