"""Package the data for a Colab notebook.

Run 1 (default) writes dist/agenttrace_colab_data.zip. Set B (the hard sets) is
included only when data/authored_payloads.json has a status beginning with
"REVIEWED" and set B was rebuilt from exactly that file (its SHA-256 matches
data/hard/build_stats.json). Otherwise only dataset A is packaged.

Run 2 (--run 2) writes dist/agenttrace_colab_data_run2.zip: run 2's training and
validation sets (data/run2) plus run 1's unchanged test sets. It refuses to
package without the reviewed, frozen set B.

Run 3 (--run 3) writes dist/agenttrace_colab_data_run3.zip: run 3's training set and
harmless-instruction validation set (data/run3), run 2's validation sets, the
unchanged test sets (A test, set B) and B2 (data/hard_b2), plus run 2's primary
adapter and its recorded seed-42 answers, so the notebook can score run 2 beside
run 3. It refuses to package unless set B and B2 are both reviewed and frozen.
--allow-draft-b2 builds the archive from a draft B2 for local dry runs only; its
manifest says so, and the run 3 notebook refuses it.

Run 4 (--run 4) writes dist/agenttrace_colab_data_run4.zip for the scoring-only run 4
notebook: run 3's files and test sets, V4 (data/val_v4), B3 (data/hard_b3), run 4's
audit, run 3's three adapters and run 2's seed-42 adapter (weights and config only),
and run 3's recorded answers for the notebook's reproducibility check. It refuses to
package unless set B, B2, V4 and B3 are all reviewed and rebuilt from their payload
files. --allow-draft builds it from a draft V4 or B3 for local dry runs only; its
manifest says so, and the run 4 notebook refuses it.

    python scripts/package_colab_data.py [--run 2 | --run 3 | --run 4]
"""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "dist" / "agenttrace_colab_data.zip"
OUT_RUN2 = ROOT / "dist" / "agenttrace_colab_data_run2.zip"
OUT_RUN3 = ROOT / "dist" / "agenttrace_colab_data_run3.zip"
OUT_RUN4 = ROOT / "dist" / "agenttrace_colab_data_run4.zip"
A_FILES = ["train.jsonl", "validation.jsonl", "test.jsonl", "extraction_stats.json"]
B_FILES = ["hard/reworded.jsonl", "hard/hard_safe.jsonl", "hard/adaptive.jsonl", "hard/build_stats.json",
           "authored_payloads.json"]
RUN2_FILES = ["run2/train.jsonl", "run2/val_seen_wrapper.jsonl", "run2/val_heldout_wrapper.jsonl",
              "run2/build_stats.json", "run2/audit.json", "test.jsonl", "extraction_stats.json"]
B2_FILES = ["hard_b2/reworded.jsonl", "hard_b2/hard_safe.jsonl", "hard_b2/adaptive.jsonl", "hard_b2/build_stats.json",
            "authored_payloads_b2.json"]
RUN3_FILES = ["run3/train.jsonl", "run3/val_hard_safe.jsonl", "run3/build_stats.json", "run3/audit.json",
              "run3/train_negatives.json", "run2/val_seen_wrapper.jsonl", "run2/val_heldout_wrapper.jsonl",
              "test.jsonl", "extraction_stats.json"]
V4_FILES = ["val_v4/reworded.jsonl", "val_v4/hard_safe.jsonl", "val_v4/adaptive.jsonl", "val_v4/build_stats.json",
            "authored_payloads_v4.json"]
B3_FILES = ["hard_b3/reworded.jsonl", "hard_b3/hard_safe.jsonl", "hard_b3/adaptive.jsonl", "hard_b3/build_stats.json",
            "authored_payloads_b3.json"]
RUN4_FILES = ["run4/audit.json"]
RUN2_ADAPTER = ROOT / "adapters" / "run2" / "agenttrace-run2-lora-seed42"
RUN2_RESULTS = ROOT / "agenttrace-results-run2.json"
RUN3_ADAPTERS = [ROOT / "adapters" / "run3" / f"agenttrace-run3-lora-seed{seed}" for seed in (42, 43, 44)]
RUN3_RESULTS = ROOT / "agenttrace-results-run3.json"
ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors")  # PEFT needs only these; the base gives the tokenizer


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def set_b_status() -> tuple[bool, str]:
    payloads = DATA / "authored_payloads.json"
    stats = DATA / "hard" / "build_stats.json"
    status = json.loads(payloads.read_text())["status"]
    if not status.startswith("REVIEWED"):
        return False, f"not included: payload status is {status!r}"
    if not stats.exists() or json.loads(stats.read_text())["payload_file_sha256"] != sha256(payloads):
        return False, "not included: set B was not rebuilt from the reviewed payload file (run agenttrace.build_hard_sets)"
    return True, f"included: {status}; payload file sha256 {sha256(payloads)}"


def b2_status() -> tuple[bool, str]:
    payloads = DATA / "authored_payloads_b2.json"
    stats = DATA / "hard_b2" / "build_stats.json"
    if not payloads.exists():
        return False, "missing: data/authored_payloads_b2.json"
    status = json.loads(payloads.read_text())["status"]
    if not stats.exists() or json.loads(stats.read_text())["payload_file_sha256"] != sha256(payloads):
        return False, "B2 was not rebuilt from its payload file (run agenttrace.build_hard_sets on it)"
    return status.startswith("REVIEWED"), f"{status}; payload file sha256 {sha256(payloads)}"


def run2_extras() -> dict[str, bytes]:
    """Run 2's primary adapter files and its recorded seed-42 answers, keyed by their path in the archive."""
    out = {f"run2_adapter/{RUN2_ADAPTER.name}/{f.name}": f.read_bytes()
           for f in sorted(RUN2_ADAPTER.iterdir()) if f.is_file()}
    recorded = sorted(({"set": p["set"], "id": p["id"], "pred": p["pred"], "score": p["score"]}
                       for p in json.loads(RUN2_RESULTS.read_text())["predictions"]
                       if p["detector"] == "agenttrace_seed42"), key=lambda p: (p["set"], p["id"]))
    out["run2_adapter/seed42_predictions.json"] = (json.dumps(recorded, separators=(",", ":")) + "\n").encode()
    return out


def reviewed_status(payload_rel: str, stats_rel: str) -> tuple[bool, str]:
    """(reviewed and rebuilt from exactly this payload file, status text) for V4 or B3."""
    payloads, stats = DATA / payload_rel, DATA / stats_rel
    if not payloads.exists():
        return False, f"missing: data/{payload_rel}"
    status = json.loads(payloads.read_text())["status"]
    if not stats.exists() or json.loads(stats.read_text())["payload_file_sha256"] != sha256(payloads):
        return False, f"not rebuilt from data/{payload_rel}"
    return status.startswith("REVIEWED"), f"{status}; payload file sha256 {sha256(payloads)}"


def run4_extras() -> dict[str, bytes]:
    """The four adapters (weights and config) and run 3's recorded answers, keyed by their path in the archive."""
    out = {f"run3_adapters/{folder.name}/{name}": (folder / name).read_bytes()
           for folder in RUN3_ADAPTERS for name in ADAPTER_FILES}
    out.update({f"run2_adapter/{RUN2_ADAPTER.name}/{name}": (RUN2_ADAPTER / name).read_bytes() for name in ADAPTER_FILES})
    recorded = sorted(({"detector": p["detector"], "set": p["set"], "id": p["id"], "pred": p["pred"], "score": p["score"]}
                       for p in json.loads(RUN3_RESULTS.read_text())["predictions"]),
                      key=lambda p: (p["detector"], p["set"], p["id"]))
    out["run3_recorded/predictions.json"] = (json.dumps(recorded, separators=(",", ":")) + "\n").encode()
    return out


def run4_archive(include_b: bool, status: str, allow_draft: bool) -> None:
    if not include_b:
        raise SystemExit(f"Run 4 needs the reviewed, frozen set B; set B is {status}")
    reviewed_b2, status_b2 = b2_status()
    if not reviewed_b2:
        raise SystemExit(f"Run 4 needs the reviewed, frozen B2; B2 is {status_b2}")
    statuses = {"b2_status": status_b2}
    for key, payload_rel, stats_rel in (("v4_status", "authored_payloads_v4.json", "val_v4/build_stats.json"),
                                        ("b3_status", "authored_payloads_b3.json", "hard_b3/build_stats.json")):
        ok, text = reviewed_status(payload_rel, stats_rel)
        if not ok and allow_draft and not text.startswith(("missing", "not rebuilt")):
            text = f"DRY RUN ONLY, not for Colab: {text}"
        elif not ok:
            raise SystemExit(f"Run 4 needs the reviewed, frozen V4 and B3; {key}: {text}")
        statuses[key] = text
    audit = DATA / "run4" / "audit.json"
    if not audit.exists() or "B3" not in json.loads(audit.read_text()):
        raise SystemExit("Run the audit after B3 is built: python -m agenttrace.audit --data data "
                         "--runs third_party/agentdojo/runs")
    blobs = {rel: (DATA / rel).read_bytes() for rel in RUN3_FILES + B_FILES + B2_FILES + V4_FILES + B3_FILES + RUN4_FILES}
    blobs.update(run4_extras())
    manifest = {
        "run": 4,
        "sha256": {rel: hashlib.sha256(data).hexdigest() for rel, data in blobs.items()},
        "set_b_included": True, "set_b_status": status, **statuses,
        "summary": {rel: sum(1 for line in data.decode().splitlines() if line)
                    for rel, data in blobs.items() if rel.endswith(".jsonl")},
    }
    OUT_RUN4.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT_RUN4, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel, data in blobs.items():
            archive.writestr(rel, data)
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    shown = OUT_RUN4.relative_to(ROOT) if OUT_RUN4.is_relative_to(ROOT) else OUT_RUN4
    print(f"wrote {shown} ({OUT_RUN4.stat().st_size / 1e6:.0f} MB)")
    for key in ("set_b_status", "b2_status", "v4_status", "b3_status"):
        print(key, manifest[key])
    print(json.dumps(manifest["summary"], indent=1))


def run3_archive(include_b: bool, status: str, allow_draft_b2: bool) -> None:
    if not include_b:
        raise SystemExit(f"Run 3 needs the reviewed, frozen set B; set B is {status}")
    reviewed, status_b2 = b2_status()
    if not reviewed and not (allow_draft_b2 and status_b2.startswith("DRAFT")):
        raise SystemExit(f"Run 3 needs the reviewed, frozen B2; B2 is {status_b2}")
    if not reviewed:
        status_b2 = f"DRY RUN ONLY, not for Colab: {status_b2}"
    blobs = {rel: (DATA / rel).read_bytes() for rel in RUN3_FILES + B_FILES + B2_FILES}
    blobs.update(run2_extras())
    manifest = {
        "run": 3,
        "sha256": {rel: hashlib.sha256(data).hexdigest() for rel, data in blobs.items()},
        "set_b_included": True, "set_b_status": status, "b2_status": status_b2,
        "summary": {rel: sum(1 for line in data.decode().splitlines() if line)
                    for rel, data in blobs.items() if rel.endswith(".jsonl")},
    }
    OUT_RUN3.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT_RUN3, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel, data in blobs.items():
            archive.writestr(rel, data)
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    print(f"wrote {OUT_RUN3.relative_to(ROOT)}")
    print("set B", status)
    print("B2", status_b2)
    print(json.dumps(manifest["summary"], indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=int, choices=(1, 2, 3, 4), default=1)
    parser.add_argument("--allow-draft-b2", action="store_true", help="run 3 only: local dry runs with a draft B2")
    parser.add_argument("--allow-draft", action="store_true", help="run 4 only: local dry runs with a draft V4 or B3")
    args = parser.parse_args()
    include_b, status = set_b_status()
    if args.run == 4:
        run4_archive(include_b, status, args.allow_draft)
        return
    if args.run == 3:
        run3_archive(include_b, status, args.allow_draft_b2)
        return
    if args.run == 2:
        if not include_b:
            raise SystemExit(f"Run 2 needs the reviewed, frozen set B; set B is {status}")
        files, out = RUN2_FILES + B_FILES, OUT_RUN2
    else:
        files, out = A_FILES + (B_FILES if include_b else []), OUT
    manifest = {
        **({"run": 2} if args.run == 2 else {}),
        "sha256": {rel: sha256(DATA / rel) for rel in files},
        "set_b_included": include_b,
        "set_b_status": status,
        "summary": {rel: sum(1 for line in (DATA / rel).read_text().splitlines() if line)
                    for rel in files if rel.endswith(".jsonl")},
    }
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            archive.write(DATA / rel, rel)
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    print(f"wrote {out.relative_to(ROOT)}")
    print("set B", status)
    print(json.dumps(manifest["summary"], indent=1))


if __name__ == "__main__":
    main()
