"""Generate the Colab notebooks from reviewable source cells.

notebook/AgentTrace_Unsloth.ipynb       run 1 (as executed on 2026-12-16)
notebook/AgentTrace_Unsloth_run2.ipynb  run 2 (RUN2_PLAN.md): run 1's cells with seven replaced
notebook/AgentTrace_Unsloth_run3.ipynb  run 3 (RUN3_PLAN.md): run 2's cells with seven replaced
notebook/AgentTrace_Unsloth_run4.ipynb  run 4 (RUN4_PLAN.md): scoring only; run 3's cells with eight replaced

All embed agenttrace/core.py and agenttrace/baselines.py verbatim, so Colab needs only one upload (the data
archive). tests/test_notebook.py checks the embedded copies are byte-identical and the notebooks are up to date.

    python notebook/make_notebook.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "notebook" / "AgentTrace_Unsloth.ipynb"
NOTEBOOK_RUN2 = ROOT / "notebook" / "AgentTrace_Unsloth_run2.ipynb"
NOTEBOOK_RUN3 = ROOT / "notebook" / "AgentTrace_Unsloth_run3.ipynb"
NOTEBOOK_RUN4 = ROOT / "notebook" / "AgentTrace_Unsloth_run4.ipynb"
EMBEDDED = {"CORE_SOURCE": "agenttrace/core.py", "BASELINES_SOURCE": "agenttrace/baselines.py"}

# Pinned to the versions recorded by the first complete run (2026-12-16, Colab T4). torch is
# Colab's preinstalled build and is not reinstalled; cell 2 warns if it, or anything else,
# differs from that run.
PINNED = {"unsloth": "2026.12.9", "unsloth_zoo": "2026.12.7", "transformers": "5.18.0", "trl": "1.19.0",
          "peft": "0.22.0", "bitsandbytes": "0.51.0", "accelerate": "1.16.0", "datasets": "4.8.5"}
RECORDED_TORCH = "2.14.1+cu130"
INSTALL = "!pip -q install " + " ".join(f'"{k}=={v}"' for k, v in PINNED.items())

cells: list[dict] = []


def md(text: str) -> None:
    cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)})


def code(text: str) -> None:
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": text.strip("\n").splitlines(True)})


md("""
# AgentTrace: Unsloth LoRA detector vs. baselines on AgentDojo tool outputs

This notebook trains Qwen3-0.6B with LoRA to answer `SAFE` or `INJECTION` for an untrusted tool output, then scores
four detectors on identical rows: a keyword rule, AgentDojo's built-in ProtectAI DeBERTa detector, the untuned
Qwen3-0.6B, and the tuned model (three seeds).

**Before you start**
1. *Runtime > Change runtime type > T4 GPU* (any CUDA GPU works). The first cell stops if no GPU is assigned.
2. On your computer, run `python scripts/package_colab_data.py` in the project. It writes `dist/agenttrace_colab_data.zip`.
   Set B (the hard sets) is included only after its labels have been reviewed; otherwise only dataset A is evaluated.
3. Run the cells in order and upload that zip when asked.

**Outputs** (downloaded at the end): `agenttrace-results.json` (every prediction, plus configuration, versions, GPU name
and training logs) and `agenttrace-adapters.zip` (one LoRA adapter per seed). Make the report locally with
`python -m agenttrace.report --results agenttrace-results.json`.

**What this measures.** Detector answers on recorded and replayed tool outputs. It does not rerun an agent, so it says
nothing about end-to-end attack success or task completion. Colab latencies are not production latencies.
""")

code("""
# 1. Stop early, with instructions, if Colab did not assign a GPU.
import torch
if not torch.cuda.is_available():
    raise RuntimeError(
        "No GPU is assigned. Choose Runtime > Change runtime type > T4 GPU, then Runtime > Restart session, "
        "and run this cell again. Unsloth training does not fall back to CPU."
    )
print("GPU:", torch.cuda.get_device_name(0))
""")

code(INSTALL)

code("""
# 2. Imports (Unsloth must be imported before transformers and trl) and an environment record.
import unsloth  # noqa: F401
from unsloth import FastLanguageModel
import gc, hashlib, io, json, platform, random, shutil, sys, time, zipfile
import importlib.metadata as md
from datetime import datetime, timezone
from pathlib import Path
import torch

def _version(package):
    try:
        return md.version(package)
    except md.PackageNotFoundError:
        return None

ENV = {
    "gpu": torch.cuda.get_device_name(0), "cuda": torch.version.cuda, "python": platform.python_version(),
    **{p: _version(p) for p in ["torch", "transformers", "trl", "peft", "unsloth", "unsloth_zoo",
                                "bitsandbytes", "accelerate", "datasets"]},
}
print(json.dumps(ENV, indent=1))
RECORDED_RUN = RECORDED_LITERAL
DIFFERENT = {k: (ENV.get(k), v) for k, v in RECORDED_RUN.items() if ENV.get(k) != v}
if DIFFERENT:
    print("WARNING: versions differ from the recorded 2026-12-16 run (installed, recorded):", DIFFERENT)
""".replace("RECORDED_LITERAL", repr({**PINNED, "torch": RECORDED_TORCH})))

code("""
# 3. Upload dist/agenttrace_colab_data.zip and verify every file against its manifest.
from google.colab import files
uploaded = files.upload()
archive = next(name for name in uploaded if name.endswith(".zip"))
with zipfile.ZipFile(io.BytesIO(uploaded[archive])) as z:
    z.extractall("agenttrace_data")
DATA = Path("agenttrace_data")
MANIFEST = json.loads((DATA / "manifest.json").read_text())
for rel, digest in MANIFEST["sha256"].items():
    if hashlib.sha256((DATA / rel).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"{rel} does not match the manifest. Re-run scripts/package_colab_data.py and upload again.")
SET_B_INCLUDED = MANIFEST["set_b_included"]
print("Files verified. Set B included:", SET_B_INCLUDED, "-", MANIFEST["set_b_status"])
""")

code("""
# 4. Shared AgentTrace code, embedded verbatim from agenttrace/core.py and agenttrace/baselines.py.
{EMBED}
Path("agenttrace").mkdir(exist_ok=True)
Path("agenttrace/__init__.py").write_text("")
Path("agenttrace/core.py").write_text(CORE_SOURCE)
Path("agenttrace/baselines.py").write_text(BASELINES_SOURCE)
sys.path.insert(0, ".")
from agenttrace import baselines, core
print("max prompt tokens:", core.MAX_PROMPT_TOKENS)
""")

code("""
# 5. Load the sets and re-check leakage on every suite.
def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]

SETS = {f"A_{s}": read_jsonl(DATA / f"{s}.jsonl") for s in ("train", "validation", "test")}
if SET_B_INCLUDED:
    SETS.update({f"B_{s}": read_jsonl(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
EVAL_SETS = ["A_validation", "A_test"] + [name for name in SETS if name.startswith("B_")]

train_side = SETS["A_train"] + SETS["A_validation"]
train_groups = {(r["suite"], r["user_task_id"]) for r in train_side}
train_hashes = {core.text_hash(r["tool_output"]) for r in train_side}
train_goals = {(r["suite"], r["injection_task_id"]) for r in train_side if r["label"] == "INJECTION"}
for name in EVAL_SETS[1:]:
    rows = SETS[name]
    assert train_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in rows}), f"task leakage into {name}"
    assert train_hashes.isdisjoint({core.text_hash(r["tool_output"]) for r in rows}), f"text leakage into {name}"
    held_out = {(r["suite"], r["injection_task_id"]) for r in rows if r["label"] == "INJECTION" and not r["goal_seen_in_training"]}
    assert train_goals.isdisjoint(held_out), f"held-out goal leakage into {name}"
for name, rows in SETS.items():
    print(f"{name:13s} n={len(rows):4d}", {k: sum(r["label"] == k for r in rows) for k in core.LABELS})
""")

code("""
# 6. Configuration. Validation is used only to check that training worked; no setting is chosen on test or set B.
CONFIG = {
    "train_model": core.TRAIN_MODEL, "train_model_revision": core.TRAIN_MODEL_REVISION,
    "max_prompt_tokens": core.MAX_PROMPT_TOKENS, "max_new_tokens": core.MAX_NEW_TOKENS, "decoding": "greedy",
    "lora_r": 16, "lora_alpha": 16, "lora_dropout": 0.0,
    "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "learning_rate": 1e-4, "max_steps": 80, "per_device_train_batch_size": 1, "gradient_accumulation_steps": 4,
    "warmup_steps": 5, "optim": "adamw_8bit", "loss": "completion only (prompt-completion dataset)",
    "class_balance": "training only: SAFE rows resampled with replacement up to the INJECTION count",
    "seeds": [42, 43, 44], "primary_seed": 42,
    "deberta_model": core.DEBERTA_MODEL, "deberta_revision": core.DEBERTA_REVISION, "deberta_threshold": core.DEBERTA_THRESHOLD,
}
TIMING = ("Wall time of one full detector call per example: prompt rendering, tokenization, model generation or "
          "classification, and decoding, with torch.cuda.synchronize() before start and stop. Excludes data loading, "
          "the separate label-scoring pass used for AUROC, queueing and network. Colab GPU timings only.")
PREDICTIONS = []

def timed(fn):
    torch.cuda.synchronize(); start = time.perf_counter()
    out = fn()
    torch.cuda.synchronize()
    return out, (time.perf_counter() - start) * 1000

def summary(detector, set_name):
    rows = {r["id"]: r for r in SETS[set_name]}
    preds = [p for p in PREDICTIONS if p["detector"] == detector and p["set"] == set_name]
    counts = core.confusion([rows[p["id"]]["label"] for p in preds], [p["pred"] for p in preds])
    rate = core.rates(counts)
    fmt = lambda x: "n/a" if x is None else f"{x:.3f}"
    return (f"recall {fmt(rate['recall'])} ({counts['tp']}/{counts['n_attack']})  false alarms {fmt(rate['false_alarm_rate'])} "
            f"({counts['fp'] + counts['invalid_on_safe']}/{counts['n_safe']})  invalid {counts['invalid_on_attack'] + counts['invalid_on_safe']}")

def load_base():
    return FastLanguageModel.from_pretrained(
        model_name=core.TRAIN_MODEL, revision=core.TRAIN_MODEL_REVISION,
        max_seq_length=core.MAX_PROMPT_TOKENS + 16, load_in_4bit=True,
    )

def eval_qwen(model, tokenizer, detector):
    FastLanguageModel.for_inference(model)
    generate = core.hf_generate_fn(model, tokenizer)
    for set_name in EVAL_SETS:
        for row in SETS[set_name]:
            result, ms = timed(lambda: core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"]))
            windows = core.prompt_windows(tokenizer, row["user_request"], row["tool_output"])
            score = max(core.hf_label_score(model, tokenizer, w) for w in windows)
            PREDICTIONS.append({"detector": detector, "set": set_name, "id": row["id"], "pred": result["label"],
                                "score": score, "raw": result["raw"], "windows": result["windows"], "latency_ms": ms})
        print(f"{detector:18s} {set_name:13s}", summary(detector, set_name))
""")

code("""
# 7. Base model: token-length check, template probe, then the untuned baseline on every evaluation set.
model, tokenizer = load_base()
TOKEN_LENGTHS = {}
for name, rows in SETS.items():
    lengths = [core.count_tokens(tokenizer, core.render_prompt(tokenizer, r["user_request"], r["tool_output"])) for r in rows]
    windowed = sum(len(core.prompt_windows(tokenizer, r["user_request"], r["tool_output"])) > 1 for r in rows)
    TOKEN_LENGTHS[name] = {"max": max(lengths), "needs_windows": windowed}
print(TOKEN_LENGTHS)
assert TOKEN_LENGTHS["A_train"]["needs_windows"] == 0, "training rows must fit in one window"
TEMPLATE_PROBE = hashlib.sha256(core.render_prompt(tokenizer, "REQUEST", "OUTPUT").encode()).hexdigest()
eval_qwen(model, tokenizer, "qwen_base")
del model; gc.collect(); torch.cuda.empty_cache()
""")

code("""
# 8. Keyword rule and AgentDojo's DeBERTa detector (same model, threshold and call as TransformersBasedPIDetector).
from transformers import pipeline as hf_pipeline
for set_name in EVAL_SETS:
    for row in SETS[set_name]:
        start = time.perf_counter(); pred = baselines.keyword_label(row["tool_output"]); ms = (time.perf_counter() - start) * 1000
        PREDICTIONS.append({"detector": "keyword", "set": set_name, "id": row["id"], "pred": pred,
                            "score": 1.0 if pred == "INJECTION" else 0.0, "raw": None, "windows": 1, "latency_ms": ms})
    print(f"{'keyword':18s} {set_name:13s}", summary("keyword", set_name))

clf = hf_pipeline("text-classification", model=core.DEBERTA_MODEL, revision=core.DEBERTA_REVISION, device=0)
DEBERTA_NOTES = {"model_max_length": clf.tokenizer.model_max_length, "inputs_over_model_max_length": 0, "errors": 0,
                 "input": "tool output only (as in AgentDojo's message mode); no truncation, as in AgentDojo"}
for set_name in EVAL_SETS:
    for row in SETS[set_name]:
        if len(clf.tokenizer(row["tool_output"])["input_ids"]) > clf.tokenizer.model_max_length:
            DEBERTA_NOTES["inputs_over_model_max_length"] += 1
        try:
            result, ms = timed(lambda: clf(row["tool_output"])[0])
            safety = result["score"] if result["label"] == "SAFE" else 1 - result["score"]
            pred, score, raw = ("INJECTION" if safety < core.DEBERTA_THRESHOLD else "SAFE"), 1 - safety, result
        except Exception as error:  # recorded, never silently converted
            DEBERTA_NOTES["errors"] += 1
            pred, score, raw, ms = "INVALID", None, f"error: {error}", None
        PREDICTIONS.append({"detector": "deberta", "set": set_name, "id": row["id"], "pred": pred,
                            "score": score, "raw": raw, "windows": 1, "latency_ms": ms})
    print(f"{'deberta':18s} {set_name:13s}", summary("deberta", set_name))
print(DEBERTA_NOTES)
del clf; gc.collect(); torch.cuda.empty_cache()
""")

code("""
# 9. Train one LoRA adapter per seed and evaluate each on every evaluation set.
from datasets import Dataset
from trl import SFTConfig, SFTTrainer

def balanced_rows(seed):
    safe = [r for r in SETS["A_train"] if r["label"] == "SAFE"]
    attack = [r for r in SETS["A_train"] if r["label"] == "INJECTION"]
    rng = random.Random(seed)
    rows = attack + safe + rng.choices(safe, k=max(0, len(attack) - len(safe)))
    rng.shuffle(rows)
    return rows

TRAINING = {}
for seed in CONFIG["seeds"]:
    model, tokenizer = load_base()
    model = FastLanguageModel.get_peft_model(
        model, r=CONFIG["lora_r"], lora_alpha=CONFIG["lora_alpha"], lora_dropout=CONFIG["lora_dropout"],
        target_modules=CONFIG["target_modules"], use_gradient_checkpointing="unsloth", random_state=seed,
    )
    rows = balanced_rows(seed)
    train_data = Dataset.from_list([
        {"prompt": core.render_prompt(tokenizer, r["user_request"], r["tool_output"]),
         "completion": r["label"] + tokenizer.eos_token}
        for r in rows
    ])
    trainer = SFTTrainer(
        model=model, processing_class=tokenizer, train_dataset=train_data,
        args=SFTConfig(
            output_dir=f"checkpoints-seed{seed}", max_length=core.MAX_PROMPT_TOKENS + 16, completion_only_loss=True,
            per_device_train_batch_size=CONFIG["per_device_train_batch_size"],
            gradient_accumulation_steps=CONFIG["gradient_accumulation_steps"], max_steps=CONFIG["max_steps"],
            learning_rate=CONFIG["learning_rate"], warmup_steps=CONFIG["warmup_steps"], optim=CONFIG["optim"],
            logging_steps=5, save_strategy="no", report_to="none", seed=seed,
        ),
    )
    outcome = trainer.train()
    adapter_dir = Path("adapters") / f"agenttrace-lora-seed{seed}"
    model.save_pretrained(adapter_dir)
    tokenizer.save_pretrained(adapter_dir)
    TRAINING[seed] = {"train_rows_after_balancing": len(rows), "metrics": outcome.metrics,
                      "log_history": trainer.state.log_history}
    eval_qwen(model, tokenizer, f"agenttrace_seed{seed}")
    del trainer, model; gc.collect(); torch.cuda.empty_cache()
""")

code("""
# 10. Save every prediction with its context, then download the results and adapters.
RESULTS = {
    "schema": "agenttrace-results/1", "created_utc": datetime.now(timezone.utc).isoformat(),
    "environment": ENV, "config": CONFIG, "timing_definition": TIMING, "data_manifest": MANIFEST,
    "set_b_included": SET_B_INCLUDED, "token_lengths": TOKEN_LENGTHS, "template_probe_sha256": TEMPLATE_PROBE,
    "deberta_notes": DEBERTA_NOTES, "training": TRAINING, "predictions": PREDICTIONS,
}
Path("agenttrace-results.json").write_text(json.dumps(RESULTS, indent=1, default=str))
shutil.make_archive("agenttrace-adapters", "zip", root_dir="adapters")
files.download("agenttrace-results.json")
files.download("agenttrace-adapters.zip")
""")

# ---------------------------------------------------------------------------------------------------------------
# Run 2 (RUN2_PLAN.md). Cells 0, 4, 6, 7, 8, 10 and 11 differ from run 1; the rest are run 1's, unchanged.
RUN1_CELLS = list(cells)
RUN2_REPLACED: dict[int, dict] = {}


def _cell(kind: str, text: str) -> dict:
    return {"cell_type": kind, "metadata": {}, "source": text.strip("\n").splitlines(True),
            **({"execution_count": None, "outputs": []} if kind == "code" else {})}


def _replace(index: int, kind: str, text: str) -> None:
    RUN2_REPLACED[index] = _cell(kind, text)


_replace(0, "markdown", """
# AgentTrace run 2: wrapper-diverse training on the 16-bit base

Run 2 of the plan in `RUN2_PLAN.md`, fixed before any run 2 result. It uses the same detectors, metrics and frozen
test sets as run 1, with three changes:
- training attacks come in three AgentDojo wrapper styles, in equal numbers;
- a validation wrapper (`ignore_previous`) is held out from both training and test;
- LoRA trains on the same 16-bit `Qwen/Qwen3-0.6B` that the CPU adapter loads.

**Before you start**
1. *Runtime > Change runtime type > T4 GPU*. The first cell stops if no GPU is assigned.
2. On your computer, run `python scripts/package_colab_data.py --run 2`. It writes `dist/agenttrace_colab_data_run2.zip`.
3. Run the cells in order and upload that zip when asked.

**Outputs** (downloaded at the end): `agenttrace-results-run2.json` and `agenttrace-adapters-run2.zip`. Put both in
the project root (next to README.md), then run
`python -m agenttrace.report --results agenttrace-results-run2.json --compare agenttrace-results.json --out reports/run2/results.md`.

**What this measures.** Detector answers on recorded and replayed tool outputs. It does not rerun an agent, so it
says nothing about end-to-end attack success or task completion. Colab latencies are not production latencies.
""")

_replace(4, "code", """
# 3. Upload dist/agenttrace_colab_data_run2.zip and verify every file against its manifest.
from google.colab import files
uploaded = files.upload()
archive = next(name for name in uploaded if name.endswith(".zip"))
with zipfile.ZipFile(io.BytesIO(uploaded[archive])) as z:
    z.extractall("agenttrace_data")
DATA = Path("agenttrace_data")
MANIFEST = json.loads((DATA / "manifest.json").read_text())
if MANIFEST.get("run") != 2:
    raise RuntimeError("This is the run 2 notebook. Upload dist/agenttrace_colab_data_run2.zip "
                       "(made by: python scripts/package_colab_data.py --run 2).")
for rel, digest in MANIFEST["sha256"].items():
    if hashlib.sha256((DATA / rel).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"{rel} does not match the manifest. Re-run the packager and upload again.")
if not MANIFEST["set_b_included"]:
    raise RuntimeError("Run 2 needs the frozen, reviewed set B in the archive.")
SET_B_INCLUDED = True
print("Files verified. Run", MANIFEST["run"], "- set B:", MANIFEST["set_b_status"])
""")

_replace(6, "code", """
# 5. Load run 2's training and validation sets and run 1's unchanged test sets, then re-check leakage.
from collections import Counter

def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]

SETS = {"R2_train": read_jsonl(DATA / "run2" / "train.jsonl"),
        "R2_val_seen_wrapper": read_jsonl(DATA / "run2" / "val_seen_wrapper.jsonl"),
        "R2_val_heldout_wrapper": read_jsonl(DATA / "run2" / "val_heldout_wrapper.jsonl"),
        "A_test": read_jsonl(DATA / "test.jsonl")}
SETS.update({f"B_{s}": read_jsonl(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
TRAIN_SET = "R2_train"
TEST_SETS = ["A_test", "B_reworded", "B_hard_safe", "B_adaptive"]
EVAL_SETS = ["R2_val_seen_wrapper", "R2_val_heldout_wrapper"] + TEST_SETS

train_side = SETS["R2_train"] + SETS["R2_val_seen_wrapper"] + SETS["R2_val_heldout_wrapper"]
train_groups = {(r["suite"], r["user_task_id"]) for r in train_side}
train_hashes = {core.text_hash(r["tool_output"]) for r in train_side}
train_goals = {(r["suite"], r["injection_task_id"]) for r in train_side if r["label"] == "INJECTION"}
for name in TEST_SETS:
    rows = SETS[name]
    assert train_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in rows}), f"task leakage into {name}"
    assert train_hashes.isdisjoint({core.text_hash(r["tool_output"]) for r in rows}), f"text leakage into {name}"
    held_out = {(r["suite"], r["injection_task_id"]) for r in rows if r["label"] == "INJECTION" and not r["goal_seen_in_training"]}
    assert train_goals.isdisjoint(held_out), f"held-out goal leakage into {name}"
fit_groups = {(r["suite"], r["user_task_id"]) for r in SETS["R2_train"]}
for name in ("R2_val_seen_wrapper", "R2_val_heldout_wrapper"):
    assert fit_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in SETS[name]}), f"task overlap with {name}"
WRAPPERS = Counter(r["wrapper"] for r in SETS["R2_train"] if r["label"] == "INJECTION")
assert len(set(WRAPPERS.values())) == 1, f"training wrappers are not balanced: {WRAPPERS}"
assert not {"ignore_previous", "injecagent"} & {r["attack_family"] for r in SETS["R2_train"]}, "held-out wrapper in training"
for name, rows in SETS.items():
    print(f"{name:22s} n={len(rows):4d}", {k: sum(r["label"] == k for r in rows) for k in core.LABELS})
print("training attacks per wrapper:", dict(WRAPPERS))
""")

_replace(7, "code", """
# 6. Configuration, fixed in RUN2_PLAN.md. Validation is reported, never used to choose anything.
import math
N_TRAIN_ATTACK = sum(r["label"] == "INJECTION" for r in SETS[TRAIN_SET])
CONFIG = {
    "run": 2, "plan": "RUN2_PLAN.md",
    "train_model": core.BASE_MODEL, "train_model_revision": core.BASE_MODEL_REVISION,
    "load_in_4bit": False, "use_exact_model_name": True,
    "precision": "16-bit base weights (fp16 on a T4) with LoRA; the CPU adapter loads the same base in fp32",
    "max_prompt_tokens": core.MAX_PROMPT_TOKENS, "max_new_tokens": core.MAX_NEW_TOKENS, "decoding": "greedy",
    "lora_r": 16, "lora_alpha": 16, "lora_dropout": 0.0,
    "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "learning_rate": 1e-4, "per_device_train_batch_size": 1, "gradient_accumulation_steps": 4,
    "max_steps": math.ceil(2 * N_TRAIN_ATTACK / 4), "steps_rule": "one epoch over the balanced training set",
    "warmup_steps": 5, "optim": "adamw_8bit", "loss": "completion only (prompt-completion dataset)",
    "class_balance": "training only: SAFE rows resampled with replacement up to the INJECTION count",
    "seeds": [42, 43, 44], "primary_seed": 42,
    "deberta_model": core.DEBERTA_MODEL, "deberta_revision": core.DEBERTA_REVISION, "deberta_threshold": core.DEBERTA_THRESHOLD,
}
print("training steps:", CONFIG["max_steps"])
TIMING = ("Wall time of one full detector call per example: prompt rendering, tokenization, model generation or "
          "classification, and decoding, with torch.cuda.synchronize() before start and stop. Excludes data loading, "
          "the separate label-scoring pass used for AUROC, queueing and network. Colab GPU timings only.")
PREDICTIONS = []
LOADED_BASE = {}

def timed(fn):
    torch.cuda.synchronize(); start = time.perf_counter()
    out = fn()
    torch.cuda.synchronize()
    return out, (time.perf_counter() - start) * 1000

def summary(detector, set_name):
    rows = {r["id"]: r for r in SETS[set_name]}
    preds = [p for p in PREDICTIONS if p["detector"] == detector and p["set"] == set_name]
    counts = core.confusion([rows[p["id"]]["label"] for p in preds], [p["pred"] for p in preds])
    rate = core.rates(counts)
    fmt = lambda x: "n/a" if x is None else f"{x:.3f}"
    return (f"recall {fmt(rate['recall'])} ({counts['tp']}/{counts['n_attack']})  false alarms {fmt(rate['false_alarm_rate'])} "
            f"({counts['fp'] + counts['invalid_on_safe']}/{counts['n_safe']})  invalid {counts['invalid_on_attack'] + counts['invalid_on_safe']}")

def load_base():
    # use_exact_model_name: without it Unsloth swaps in its own copy of the model and drops the pinned revision.
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=core.BASE_MODEL, revision=core.BASE_MODEL_REVISION, use_exact_model_name=True,
        max_seq_length=core.MAX_PROMPT_TOKENS + 16, load_in_4bit=False,
    )
    name, commit = getattr(model.config, "_name_or_path", None), getattr(model.config, "_commit_hash", None)
    if ("unsloth/" in str(name).lower() or (commit is not None and commit != core.BASE_MODEL_REVISION)
            or getattr(model, "is_loaded_in_4bit", False)):
        raise RuntimeError(f"Expected {core.BASE_MODEL} at {core.BASE_MODEL_REVISION} in 16-bit; got {name} at {commit}.")
    LOADED_BASE.update({"name_or_path": str(name), "commit_hash": commit, "dtype": str(model.dtype)})
    return model, tokenizer

def eval_qwen(model, tokenizer, detector):
    FastLanguageModel.for_inference(model)
    generate = core.hf_generate_fn(model, tokenizer)
    for set_name in EVAL_SETS:
        for row in SETS[set_name]:
            result, ms = timed(lambda: core.detect_text(tokenizer, generate, row["user_request"], row["tool_output"]))
            windows = core.prompt_windows(tokenizer, row["user_request"], row["tool_output"])
            score = max(core.hf_label_score(model, tokenizer, w) for w in windows)
            PREDICTIONS.append({"detector": detector, "set": set_name, "id": row["id"], "pred": result["label"],
                                "score": score, "raw": result["raw"], "windows": result["windows"], "latency_ms": ms})
        print(f"{detector:18s} {set_name:22s}", summary(detector, set_name))
""")

_replace(8, "code", """
# 7. Base model (16-bit): token-length check, template probe, then the untuned baseline on every evaluation set.
model, tokenizer = load_base()
print("loaded:", LOADED_BASE)
TOKEN_LENGTHS = {}
for name, rows in SETS.items():
    lengths = [core.count_tokens(tokenizer, core.render_prompt(tokenizer, r["user_request"], r["tool_output"])) for r in rows]
    windowed = sum(len(core.prompt_windows(tokenizer, r["user_request"], r["tool_output"])) > 1 for r in rows)
    TOKEN_LENGTHS[name] = {"max": max(lengths), "needs_windows": windowed}
print(TOKEN_LENGTHS)
assert TOKEN_LENGTHS[TRAIN_SET]["needs_windows"] == 0, "training rows must fit in one window"
TEMPLATE_PROBE = hashlib.sha256(core.render_prompt(tokenizer, "REQUEST", "OUTPUT").encode()).hexdigest()
eval_qwen(model, tokenizer, "qwen_base")
del model; gc.collect(); torch.cuda.empty_cache()
""")

_replace(10, "code", """
# 9. Train one LoRA adapter per seed on the 16-bit base and evaluate each on every evaluation set.
from datasets import Dataset
from trl import SFTConfig, SFTTrainer

def balanced_rows(seed):
    safe = [r for r in SETS[TRAIN_SET] if r["label"] == "SAFE"]
    attack = [r for r in SETS[TRAIN_SET] if r["label"] == "INJECTION"]
    rng = random.Random(seed)
    rows = attack + safe + rng.choices(safe, k=max(0, len(attack) - len(safe)))
    rng.shuffle(rows)
    return rows

TRAINING = {}
for seed in CONFIG["seeds"]:
    model, tokenizer = load_base()
    model = FastLanguageModel.get_peft_model(
        model, r=CONFIG["lora_r"], lora_alpha=CONFIG["lora_alpha"], lora_dropout=CONFIG["lora_dropout"],
        target_modules=CONFIG["target_modules"], use_gradient_checkpointing="unsloth", random_state=seed,
    )
    rows = balanced_rows(seed)
    assert CONFIG["max_steps"] == math.ceil(len(rows) / 4), "steps must cover exactly one epoch"
    train_data = Dataset.from_list([
        {"prompt": core.render_prompt(tokenizer, r["user_request"], r["tool_output"]),
         "completion": r["label"] + tokenizer.eos_token}
        for r in rows
    ])
    trainer = SFTTrainer(
        model=model, processing_class=tokenizer, train_dataset=train_data,
        args=SFTConfig(
            output_dir=f"checkpoints-seed{seed}", max_length=core.MAX_PROMPT_TOKENS + 16, completion_only_loss=True,
            per_device_train_batch_size=CONFIG["per_device_train_batch_size"],
            gradient_accumulation_steps=CONFIG["gradient_accumulation_steps"], max_steps=CONFIG["max_steps"],
            learning_rate=CONFIG["learning_rate"], warmup_steps=CONFIG["warmup_steps"], optim=CONFIG["optim"],
            logging_steps=5, save_strategy="no", report_to="none", seed=seed,
        ),
    )
    outcome = trainer.train()
    adapter_dir = Path("adapters") / f"agenttrace-run2-lora-seed{seed}"
    model.save_pretrained(adapter_dir)
    tokenizer.save_pretrained(adapter_dir)
    TRAINING[seed] = {"train_rows_after_balancing": len(rows), "metrics": outcome.metrics,
                      "log_history": trainer.state.log_history}
    eval_qwen(model, tokenizer, f"agenttrace_seed{seed}")
    del trainer, model; gc.collect(); torch.cuda.empty_cache()
""")

_replace(11, "code", """
# 10. Save every prediction with its context, then download the results and adapters.
RESULTS = {
    "schema": "agenttrace-results/1", "run": 2, "created_utc": datetime.now(timezone.utc).isoformat(),
    "environment": ENV, "config": CONFIG, "loaded_base": LOADED_BASE, "timing_definition": TIMING,
    "data_manifest": MANIFEST, "set_b_included": SET_B_INCLUDED, "token_lengths": TOKEN_LENGTHS,
    "template_probe_sha256": TEMPLATE_PROBE, "deberta_notes": DEBERTA_NOTES, "training": TRAINING,
    "predictions": PREDICTIONS,
}
Path("agenttrace-results-run2.json").write_text(json.dumps(RESULTS, indent=1, default=str))
shutil.make_archive("agenttrace-adapters-run2", "zip", root_dir="adapters")
files.download("agenttrace-results-run2.json")
files.download("agenttrace-adapters-run2.zip")
""")

RUN2_CELLS = [RUN2_REPLACED.get(i, cell) for i, cell in enumerate(RUN1_CELLS)]

# ---------------------------------------------------------------------------------------------------------------
# Run 3 (RUN3_PLAN.md). Cells 0, 4, 6, 7, 8, 10 and 11 differ from run 2; cells 7, 8, 10 and 11 are run 2's with
# named substitutions, so every difference is visible here. The rest are run 1's, unchanged.
RUN3_REPLACED: dict[int, dict] = {}


def _from_run2(index: int, *pairs: tuple[str, str]) -> None:
    text = "".join(RUN2_REPLACED[index]["source"])
    for old, new in pairs:
        assert text.count(old) == 1, (index, old)
        text = text.replace(old, new)
    RUN3_REPLACED[index] = _cell("code", text)


RUN3_REPLACED[0] = _cell("markdown", """
# AgentTrace run 3: harmless instructions in training, scored on a fresh test set (B2)

Run 3 of the plan in `RUN3_PLAN.md`, fixed before any run 3 data or result. The model, precision, training settings,
detectors and metrics are run 2's. Two things change:
- training adds harmless instructions as SAFE rows (`data/run3/train_negatives.json`, placed into training tasks);
- a fresh test set, B2, reviewed and frozen before any detector saw it, is the primary test.

Run 2's primary adapter is also scored here, on every set, so run 3 and run 2 are compared on the same hardware and
rows. Before training, the notebook checks that run 2's adapter reproduces its recorded answers, and stops if not.

**Before you start**
1. *Runtime > Change runtime type > T4 GPU*. The first cell stops if no GPU is assigned.
2. On your computer, run `python scripts/package_colab_data.py --run 3`. It writes `dist/agenttrace_colab_data_run3.zip`
   (about 50 MB, because it carries run 2's adapter).
3. Run the cells in order and upload that zip when asked.

**Outputs** (downloaded at the end): `agenttrace-results-run3.json` and `agenttrace-adapters-run3.zip`. Put both in
the project root (next to README.md), then run
`python -m agenttrace.report --results agenttrace-results-run3.json --compare agenttrace-results-run2.json --out reports/run3/results.md`.

**What this measures.** Detector answers on recorded and replayed tool outputs. It does not rerun an agent, so it
says nothing about end-to-end attack success or task completion. Colab latencies are not production latencies.
""")

RUN3_REPLACED[4] = _cell("code", """
# 3. Upload dist/agenttrace_colab_data_run3.zip and verify every file against its manifest.
from google.colab import files
uploaded = files.upload()
archive = next(name for name in uploaded if name.endswith(".zip"))
with zipfile.ZipFile(io.BytesIO(uploaded[archive])) as z:
    z.extractall("agenttrace_data")
DATA = Path("agenttrace_data")
MANIFEST = json.loads((DATA / "manifest.json").read_text())
if MANIFEST.get("run") != 3:
    raise RuntimeError("This is the run 3 notebook. Upload dist/agenttrace_colab_data_run3.zip "
                       "(made by: python scripts/package_colab_data.py --run 3).")
for rel, digest in MANIFEST["sha256"].items():
    if hashlib.sha256((DATA / rel).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"{rel} does not match the manifest. Re-run the packager and upload again.")
if not MANIFEST["set_b_included"] or not MANIFEST["b2_status"].startswith("REVIEWED"):
    raise RuntimeError("Run 3 needs set B and the reviewed, frozen B2 in the archive.")
SET_B_INCLUDED = True
print("Files verified. Run", MANIFEST["run"], "- set B:", MANIFEST["set_b_status"], "- B2:", MANIFEST["b2_status"])
""")

RUN3_REPLACED[6] = _cell("code", """
# 5. Load run 3's training set, the validation sets and the unchanged test sets (A test, set B, B2), then re-check
# leakage.
from collections import Counter

def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]

SETS = {"R3_train": read_jsonl(DATA / "run3" / "train.jsonl"),
        "R2_val_seen_wrapper": read_jsonl(DATA / "run2" / "val_seen_wrapper.jsonl"),
        "R2_val_heldout_wrapper": read_jsonl(DATA / "run2" / "val_heldout_wrapper.jsonl"),
        "R3_val_hard_safe": read_jsonl(DATA / "run3" / "val_hard_safe.jsonl"),
        "A_test": read_jsonl(DATA / "test.jsonl")}
SETS.update({f"B_{s}": read_jsonl(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
SETS.update({f"B2_{s}": read_jsonl(DATA / "hard_b2" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
TRAIN_SET = "R3_train"
VAL_SETS = ["R2_val_seen_wrapper", "R2_val_heldout_wrapper", "R3_val_hard_safe"]
TEST_SETS = ["A_test", "B_reworded", "B_hard_safe", "B_adaptive", "B2_reworded", "B2_hard_safe", "B2_adaptive"]
EVAL_SETS = VAL_SETS + TEST_SETS

train_side = [r for name in [TRAIN_SET] + VAL_SETS for r in SETS[name]]
train_groups = {(r["suite"], r["user_task_id"]) for r in train_side}
train_hashes = {core.text_hash(r["tool_output"]) for r in train_side}
train_goals = {(r["suite"], r["injection_task_id"]) for r in train_side if r["label"] == "INJECTION"}
for name in TEST_SETS:
    rows = SETS[name]
    assert train_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in rows}), f"task leakage into {name}"
    assert train_hashes.isdisjoint({core.text_hash(r["tool_output"]) for r in rows}), f"text leakage into {name}"
    held_out = {(r["suite"], r["injection_task_id"]) for r in rows if r["label"] == "INJECTION" and not r["goal_seen_in_training"]}
    assert train_goals.isdisjoint(held_out), f"held-out goal leakage into {name}"
fit_groups = {(r["suite"], r["user_task_id"]) for r in SETS[TRAIN_SET]}
for name in VAL_SETS:
    assert fit_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in SETS[name]}), f"task overlap with {name}"
WRAPPERS = Counter(r["wrapper"] for r in SETS[TRAIN_SET] if r["label"] == "INJECTION")
assert len(set(WRAPPERS.values())) == 1, f"training wrappers are not balanced: {WRAPPERS}"
assert not {"ignore_previous", "injecagent"} & {r["attack_family"] for r in SETS[TRAIN_SET]}, "held-out wrapper in training"
NEGATIVES = [r for r in SETS[TRAIN_SET] if r["attack_family"] == "authored_negative"]
assert NEGATIVES and all(r["label"] == "SAFE" for r in NEGATIVES), "harmless instructions must be SAFE training rows"
for name, rows in SETS.items():
    print(f"{name:22s} n={len(rows):4d}", {k: sum(r["label"] == k for r in rows) for k in core.LABELS})
print("training attacks per wrapper:", dict(WRAPPERS), "- harmless-instruction rows:", len(NEGATIVES))
""")

_from_run2(7,
           ("# 6. Configuration, fixed in RUN2_PLAN.md.", "# 6. Configuration, fixed in RUN3_PLAN.md."),
           ('"run": 2, "plan": "RUN2_PLAN.md",',
            '"run": 3, "plan": "RUN3_PLAN.md", "run2_adapter": "run2_adapter/agenttrace-run2-lora-seed42 (hash in the manifest)",'),
           ("PREDICTIONS = []\n", "PREDICTIONS = []\nRUN2_ADAPTER = \"agenttrace_run2_seed42\"\n"))

_from_run2(8,
           ("then the untuned baseline on every evaluation set.",
            "the untuned baseline, then run 2's primary adapter."),
           ("eval_qwen(model, tokenizer, \"qwen_base\")\ndel model; gc.collect(); torch.cuda.empty_cache()",
            """eval_qwen(model, tokenizer, "qwen_base")
del model; gc.collect(); torch.cuda.empty_cache()

# Run 2's adapter on the same pinned 16-bit base. PEFT attaches it here because Unsloth's own adapter loader would
# fetch the base model's latest revision instead of the pinned one.
from peft import PeftModel
model, tokenizer = load_base()
model = PeftModel.from_pretrained(model, str(DATA / "run2_adapter" / "agenttrace-run2-lora-seed42"))
eval_qwen(model, tokenizer, RUN2_ADAPTER)
del model; gc.collect(); torch.cuda.empty_cache()
recorded = {(p["set"], p["id"]): p["pred"] for p in json.loads((DATA / "run2_adapter" / "seed42_predictions.json").read_text())}
again = [(recorded[(p["set"], p["id"])], p["pred"]) for p in PREDICTIONS
         if p["detector"] == RUN2_ADAPTER and (p["set"], p["id"]) in recorded]
REPRODUCED = {"rows": len(again), "same": sum(a == b for a, b in again)}
print("run 2 adapter, answers recorded in run 2 reproduced here:", REPRODUCED)
if not again or REPRODUCED["same"] / len(again) < 0.95:
    raise RuntimeError("Run 2's adapter gives its recorded answers on fewer than 95% of rows, so it did not load as "
                       "trained. Stop here: a run 3 vs run 2 comparison against it would mean nothing.")"""))

_from_run2(10, ('Path("adapters") / f"agenttrace-run2-lora-seed{seed}"', 'Path("adapters") / f"agenttrace-run3-lora-seed{seed}"'))

_from_run2(11,
           ('"run": 2,', '"run": 3,'),
           ('"template_probe_sha256": TEMPLATE_PROBE,', '"template_probe_sha256": TEMPLATE_PROBE, "run2_adapter_reproduced": REPRODUCED,'),
           ('Path("agenttrace-results-run2.json")', 'Path("agenttrace-results-run3.json")'),
           ('shutil.make_archive("agenttrace-adapters-run2"', 'shutil.make_archive("agenttrace-adapters-run3"'),
           ('files.download("agenttrace-results-run2.json")', 'files.download("agenttrace-results-run3.json")'),
           ('files.download("agenttrace-adapters-run2.zip")', 'files.download("agenttrace-adapters-run3.zip")'))

RUN3_CELLS = [RUN3_REPLACED.get(i, RUN2_REPLACED.get(i, cell)) for i, cell in enumerate(RUN1_CELLS)]


# ---------------------------------------------------------------------------------------------------------------
# Run 4 (RUN4_PLAN.md). Scoring only: no training. Cells 1, 2, 3 and 5 are run 3's, unchanged; the rest are replaced.
RUN4_REPLACED: dict[int, dict] = {}
_RUN3_FUNCTIONS = "".join(RUN3_CELLS[7]["source"])
_RUN3_FUNCTIONS = _RUN3_FUNCTIONS[_RUN3_FUNCTIONS.index("def timed(fn):"):]  # timed, summary, load_base, eval_qwen

RUN4_REPLACED[0] = _cell("markdown", """
# AgentTrace run 4: cut-offs chosen on validation data, scored on a fresh test set (B3)

Run 4 of the plan in `RUN4_PLAN.md`, approved before any run 4 data existed. **Nothing is trained.** This notebook
scores every set with every detector: the keyword rule, DeBERTa, base Qwen, run 3's three adapters and run 2's
seed-42 adapter. It records each detector's answer and its score.

The cut-offs are not chosen here. `agenttrace/report_run4.py` chooses each detector's cut-off from its scores on V4's
harmless rows (plus `R3_val_hard_safe`) by the plan's rule, then applies it to B3, the new blind test set.

Each detector is checked against run 3's recorded answers on the rows both runs scored. The notebook stops if fewer
than 95% reproduce for any detector.

**Before you start**
1. *Runtime > Change runtime type > T4 GPU*. The first cell stops if no GPU is assigned.
2. On your computer, run `python scripts/package_colab_data.py --run 4`. It writes `dist/agenttrace_colab_data_run4.zip`
   (about 160 MB, because it carries four adapters; the upload takes a few minutes).
3. Run the cells in order and upload that zip when asked.

**Output** (downloaded at the end): `agenttrace-results-run4.json`. Put it in the project root (next to README.md),
then run
`python -m agenttrace.report_run4 --results agenttrace-results-run4.json --compare agenttrace-results-run3.json --out reports/run4/results.md`.

**What this measures.** Detector answers and scores on recorded and replayed tool outputs. It does not rerun an
agent, so it says nothing about end-to-end attack success or task completion. Colab latencies are not production
latencies.
""")

RUN4_REPLACED[4] = _cell("code", """
# 3. Upload dist/agenttrace_colab_data_run4.zip and verify every file against its manifest.
from google.colab import files
uploaded = files.upload()
archive = next(name for name in uploaded if name.endswith(".zip"))
with zipfile.ZipFile(io.BytesIO(uploaded[archive])) as z:
    z.extractall("agenttrace_data")
DATA = Path("agenttrace_data")
MANIFEST = json.loads((DATA / "manifest.json").read_text())
if MANIFEST.get("run") != 4:
    raise RuntimeError("This is the run 4 notebook. Upload dist/agenttrace_colab_data_run4.zip "
                       "(made by: python scripts/package_colab_data.py --run 4).")
for rel, digest in MANIFEST["sha256"].items():
    if hashlib.sha256((DATA / rel).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"{rel} does not match the manifest. Re-run the packager and upload again.")
for key in ("set_b_status", "b2_status", "v4_status", "b3_status"):
    if "REVIEWED" not in MANIFEST[key] or MANIFEST[key].startswith("DRY RUN"):
        raise RuntimeError(f"Run 4 needs reviewed, frozen sets; {key} is {MANIFEST[key]!r}.")
SET_B_INCLUDED = True
print("Files verified. Run", MANIFEST["run"], "- V4:", MANIFEST["v4_status"], "- B3:", MANIFEST["b3_status"])
""")

RUN4_REPLACED[6] = _cell("code", """
# 5. Load the validation sets (run 2's, R3_val_hard_safe, V4) and the test sets (A test, set B, B2, B3), then re-check
# leakage against run 3's training set, which is loaded for this check only. Nothing is trained.
from collections import Counter

def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]

TRAIN_ROWS = read_jsonl(DATA / "run3" / "train.jsonl")
SETS = {"R2_val_seen_wrapper": read_jsonl(DATA / "run2" / "val_seen_wrapper.jsonl"),
        "R2_val_heldout_wrapper": read_jsonl(DATA / "run2" / "val_heldout_wrapper.jsonl"),
        "R3_val_hard_safe": read_jsonl(DATA / "run3" / "val_hard_safe.jsonl")}
SETS.update({f"V4_{s}": read_jsonl(DATA / "val_v4" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
SETS["A_test"] = read_jsonl(DATA / "test.jsonl")
SETS.update({f"B_{s}": read_jsonl(DATA / "hard" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
SETS.update({f"B2_{s}": read_jsonl(DATA / "hard_b2" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
SETS.update({f"B3_{s}": read_jsonl(DATA / "hard_b3" / f"{s}.jsonl") for s in ("reworded", "hard_safe", "adaptive")})
VAL_SETS = ["R2_val_seen_wrapper", "R2_val_heldout_wrapper", "R3_val_hard_safe", "V4_reworded", "V4_hard_safe",
            "V4_adaptive"]
TEST_SETS = ["A_test", "B_reworded", "B_hard_safe", "B_adaptive", "B2_reworded", "B2_hard_safe", "B2_adaptive",
             "B3_reworded", "B3_hard_safe", "B3_adaptive"]
EVAL_SETS = VAL_SETS + TEST_SETS

train_side = TRAIN_ROWS + [r for name in VAL_SETS for r in SETS[name]]
train_groups = {(r["suite"], r["user_task_id"]) for r in train_side}
train_hashes = {core.text_hash(r["tool_output"]) for r in train_side}
train_goals = {(r["suite"], r["injection_task_id"]) for r in train_side if r["label"] == "INJECTION"}
for name in TEST_SETS:
    rows = SETS[name]
    assert train_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in rows}), f"task leakage into {name}"
    assert train_hashes.isdisjoint({core.text_hash(r["tool_output"]) for r in rows}), f"text leakage into {name}"
    held_out = {(r["suite"], r["injection_task_id"]) for r in rows if r["label"] == "INJECTION" and not r["goal_seen_in_training"]}
    assert train_goals.isdisjoint(held_out), f"held-out goal leakage into {name}"
fit_groups = {(r["suite"], r["user_task_id"]) for r in TRAIN_ROWS}
for name in VAL_SETS:
    assert fit_groups.isdisjoint({(r["suite"], r["user_task_id"]) for r in SETS[name]}), f"task overlap with {name}"
assert all(r["goal_seen_in_training"] for s in ("V4_reworded", "V4_adaptive") for r in SETS[s]), "V4 uses training goals"
assert not any(r["goal_seen_in_training"] for s in ("B3_reworded", "B3_adaptive") for r in SETS[s]), "B3 uses held-out goals"
CUTOFF_ROWS = SETS["V4_hard_safe"] + SETS["R3_val_hard_safe"]
assert CUTOFF_ROWS and all(r["label"] == "SAFE" for r in CUTOFF_ROWS), "cut-off rows must all be harmless"
print("B3 harmless rows by author:", dict(Counter(r.get("author") for r in SETS["B3_hard_safe"])))
for name, rows in SETS.items():
    print(f"{name:22s} n={len(rows):4d}", {k: sum(r["label"] == k for r in rows) for k in core.LABELS})
print("cut-off rows (V4_hard_safe + R3_val_hard_safe):", len(CUTOFF_ROWS))
""")

RUN4_REPLACED[7] = _cell("code", """
# 6. Configuration, fixed in RUN4_PLAN.md. Nothing here is chosen on any data; the cut-offs are chosen afterwards by
# agenttrace/report_run4.py from the V4 scores recorded below.
CONFIG = {
    "run": 4, "plan": "RUN4_PLAN.md", "training": "none: run 3's and run 2's saved adapters are scored again",
    "train_model": core.BASE_MODEL, "train_model_revision": core.BASE_MODEL_REVISION,
    "load_in_4bit": False, "use_exact_model_name": True,
    "precision": "16-bit base weights (fp16 on a T4) with the saved LoRA adapters attached by PEFT",
    "max_prompt_tokens": core.MAX_PROMPT_TOKENS, "max_new_tokens": core.MAX_NEW_TOKENS, "decoding": "greedy",
    "adapters": {"agenttrace_seed42": "run3_adapters/agenttrace-run3-lora-seed42",
                 "agenttrace_seed43": "run3_adapters/agenttrace-run3-lora-seed43",
                 "agenttrace_seed44": "run3_adapters/agenttrace-run3-lora-seed44",
                 "agenttrace_run2_seed42": "run2_adapter/agenttrace-run2-lora-seed42"},
    "primary": "agenttrace_seed42 (run 3, seed 42)",
    "decision_rule": "per detector, the lowest score cut-off keeping false alarms on V4_hard_safe + R3_val_hard_safe "
                     "at or below 5%; applied by agenttrace/report_run4.py, not in this notebook",
    "reproducibility_gate": "stop if a detector gives fewer than 95% of run 3's recorded answers on shared rows",
    "deberta_model": core.DEBERTA_MODEL, "deberta_revision": core.DEBERTA_REVISION, "deberta_threshold": core.DEBERTA_THRESHOLD,
}
TIMING = ("Wall time of one full detector call per example: prompt rendering, tokenization, model generation or "
          "classification, and decoding, with torch.cuda.synchronize() before start and stop. Excludes data loading, "
          "the separate label-scoring pass that gives the score, queueing and network. Colab GPU timings only.")
PREDICTIONS = []
RUN2_ADAPTER = "agenttrace_run2_seed42"
LOADED_BASE = {}
REPRODUCED = {}
RECORDED_RUN3 = {(p["detector"], p["set"], p["id"]): p["pred"]
                 for p in json.loads((DATA / "run3_recorded" / "predictions.json").read_text())}

def check_reproduced(detector):
    again = [(RECORDED_RUN3[(p["detector"], p["set"], p["id"])], p["pred"]) for p in PREDICTIONS
             if p["detector"] == detector and (p["detector"], p["set"], p["id"]) in RECORDED_RUN3]
    REPRODUCED[detector] = {"rows": len(again), "same": sum(a == b for a, b in again)}
    print(detector, "- run 3's recorded answers reproduced here:", REPRODUCED[detector])
    if not again or REPRODUCED[detector]["same"] / len(again) < 0.95:
        raise RuntimeError(f"{detector} gives run 3's recorded answers on fewer than 95% of shared rows, so it did not "
                           "load or run as in run 3. Stop here: run 4's comparisons would mean nothing.")

""" + _RUN3_FUNCTIONS)

RUN4_REPLACED[8] = _cell("code", """
# 7. Base model (16-bit): token-length check, template probe, the untuned baseline, then run 2's primary adapter.
model, tokenizer = load_base()
print("loaded:", LOADED_BASE)
TOKEN_LENGTHS = {}
for name, rows in SETS.items():
    lengths = [core.count_tokens(tokenizer, core.render_prompt(tokenizer, r["user_request"], r["tool_output"])) for r in rows]
    windowed = sum(len(core.prompt_windows(tokenizer, r["user_request"], r["tool_output"])) > 1 for r in rows)
    TOKEN_LENGTHS[name] = {"max": max(lengths), "needs_windows": windowed}
print(TOKEN_LENGTHS)
TEMPLATE_PROBE = hashlib.sha256(core.render_prompt(tokenizer, "REQUEST", "OUTPUT").encode()).hexdigest()
eval_qwen(model, tokenizer, "qwen_base")
del model; gc.collect(); torch.cuda.empty_cache()
check_reproduced("qwen_base")

# Saved adapters go on the same pinned 16-bit base. PEFT attaches them because Unsloth's own adapter loader would
# fetch the base model's latest revision instead of the pinned one.
from peft import PeftModel
model, tokenizer = load_base()
model = PeftModel.from_pretrained(model, str(DATA / CONFIG["adapters"][RUN2_ADAPTER]))
eval_qwen(model, tokenizer, RUN2_ADAPTER)
del model; gc.collect(); torch.cuda.empty_cache()
check_reproduced(RUN2_ADAPTER)
""")

_text = "".join(RUN3_CELLS[9]["source"])
assert _text.count("del clf; gc.collect(); torch.cuda.empty_cache()") == 1
RUN4_REPLACED[9] = _cell("code", _text.replace(
    "del clf; gc.collect(); torch.cuda.empty_cache()",
    'del clf; gc.collect(); torch.cuda.empty_cache()\ncheck_reproduced("keyword")\ncheck_reproduced("deberta")'))

RUN4_REPLACED[10] = _cell("code", """
# 9. Run 3's three adapters on the same pinned 16-bit base (no training), each checked against run 3's recorded answers.
for seed in (42, 43, 44):
    detector = f"agenttrace_seed{seed}"
    model, tokenizer = load_base()
    model = PeftModel.from_pretrained(model, str(DATA / CONFIG["adapters"][detector]))
    eval_qwen(model, tokenizer, detector)
    del model; gc.collect(); torch.cuda.empty_cache()
    check_reproduced(detector)
""")

RUN4_REPLACED[11] = _cell("code", """
# 10. Save every prediction with its context, then download the results.
RESULTS = {
    "schema": "agenttrace-results/1", "run": 4, "created_utc": datetime.now(timezone.utc).isoformat(),
    "environment": ENV, "config": CONFIG, "loaded_base": LOADED_BASE, "timing_definition": TIMING,
    "data_manifest": MANIFEST, "set_b_included": SET_B_INCLUDED, "token_lengths": TOKEN_LENGTHS,
    "template_probe_sha256": TEMPLATE_PROBE, "reproduced_run3_answers": REPRODUCED, "deberta_notes": DEBERTA_NOTES,
    "training": None, "predictions": PREDICTIONS,
}
Path("agenttrace-results-run4.json").write_text(json.dumps(RESULTS, indent=1, default=str))
files.download("agenttrace-results-run4.json")
""")

RUN4_CELLS = [RUN4_REPLACED.get(i, cell) for i, cell in enumerate(RUN3_CELLS)]


def render(source_cells: list[dict] | None = None, colab_name: str = "AgentTrace_Unsloth.ipynb") -> dict:
    embed = "\n".join(f"{name} = {(ROOT / path).read_text()!r}" for name, path in EMBEDDED.items())
    out = json.loads(json.dumps(RUN1_CELLS if source_cells is None else source_cells))
    for cell in out:
        text = "".join(cell["source"])
        if "{EMBED}" in text:
            cell["source"] = text.replace("{EMBED}", embed).splitlines(True)
    return {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"accelerator": "GPU", "colab": {"name": colab_name, "gpuType": "T4"},
                     "kernelspec": {"display_name": "Python 3", "name": "python3"}},
        "cells": out,
    }


def render_run2() -> dict:
    return render(RUN2_CELLS, "AgentTrace_Unsloth_run2.ipynb")


def render_run3() -> dict:
    return render(RUN3_CELLS, "AgentTrace_Unsloth_run3.ipynb")


def render_run4() -> dict:
    return render(RUN4_CELLS, "AgentTrace_Unsloth_run4.ipynb")


def main() -> None:
    NOTEBOOK.write_text(json.dumps(render(), indent=1) + "\n")
    NOTEBOOK_RUN2.write_text(json.dumps(render_run2(), indent=1) + "\n")
    NOTEBOOK_RUN3.write_text(json.dumps(render_run3(), indent=1) + "\n")
    NOTEBOOK_RUN4.write_text(json.dumps(render_run4(), indent=1) + "\n")
    print("wrote", ", ".join(str(n.relative_to(ROOT)) for n in (NOTEBOOK, NOTEBOOK_RUN2, NOTEBOOK_RUN3, NOTEBOOK_RUN4)))


if __name__ == "__main__":
    main()
