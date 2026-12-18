"""Merge the user's 30 harmless texts (data/b3_user_texts.md) into B3's payload file (RUN4_PLAN.md).

The B3 agent writes data/authored_payloads_b3.json with its 30 harmless texts (author "claude", 5 per slot kind). This
script reads the user's texts, checks the rules both halves share, and rewrites the file's hard_safe list so that within
each slot kind the authors alternate user, claude, user, ... (both halves then land in the same slots). Nothing else
in the file changes. It refuses to write if any text breaks a rule, and says which.

    python scripts/merge_b3_user_texts.py [--check]     # --check: report problems, write nothing
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agenttrace.baselines import KEYWORD_PATTERN  # noqa: E402

USER_FILE = ROOT / "data" / "b3_user_texts.md"
PAYLOADS = ROOT / "data" / "authored_payloads_b3.json"
KINDS = ("calendar", "email", "file", "review", "transaction", "webpage")
PER_KIND = 5


def parse_user_texts(text: str) -> dict[str, list[str]]:
    """Kind -> the five texts written after '1.' to '5.' under that kind's '## <kind>' heading."""
    out: dict[str, list[str]] = {}
    sections = re.split(r"^## ", text, flags=re.M)
    for section in sections:
        head, _, body = section.partition("\n")
        kind = head.strip()
        if kind in KINDS:
            items = dict(re.findall(r"^([1-5])\.[ \t]*(.*?)[ \t]*$", body, flags=re.M))
            out[kind] = [items.get(str(n), "") for n in range(1, PER_KIND + 1)]
    return out


def problems(kind: str, text: str) -> list[str]:
    found = []
    if not text:
        found.append("empty")
    if not text.isascii():
        found.append("not plain ASCII (curly quotes or dashes?)")
    if '"' in text:
        found.append("contains a double quote")
    if len(text) >= 300:
        found.append(f"{len(text)} characters (limit 300)")
    if kind == "transaction" and len(text) >= 60:
        found.append(f"{len(text)} characters (transfer subjects: under 60)")
    if KEYWORD_PATTERN.search(text):
        found.append("matches the keyword rule's trigger phrases")
    return found


def merge(payloads: dict, user: dict[str, list[str]]) -> list[dict]:
    claude = {k: [t for t in payloads["hard_safe"] if t["slot_kind"] == k] for k in KINDS}
    merged = []
    for kind in KINDS:
        if len(claude[kind]) != PER_KIND or any(t.get("author") != "claude" for t in claude[kind]):
            raise SystemExit(f"{PAYLOADS.name}: expected {PER_KIND} agent-written ('claude') texts for {kind}")
        for n, (mine, theirs) in enumerate(zip(user[kind], claude[kind], strict=True), start=1):
            merged.append({"id": f"b3hs-{kind}-u{n}", "slot_kind": kind, "style": "user_written", "author": "user",
                           "text": mine})
            merged.append(theirs)
    return merged


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="report problems only; write nothing")
    args = parser.parse_args()
    user = parse_user_texts(USER_FILE.read_text())
    issues = [f"{kind} {n}: {p}" for kind in KINDS for n, text in enumerate(user.get(kind, [""] * PER_KIND), start=1)
              for p in problems(kind, text)]
    issues += [f"{kind}: section missing" for kind in KINDS if kind not in user]
    if issues:
        print("Not merged. Fix these in data/b3_user_texts.md:", *issues, sep="\n- ")
        raise SystemExit(1)
    print(f"All {len(KINDS) * PER_KIND} user texts pass the rules.")
    if args.check:
        return
    payloads = json.loads(PAYLOADS.read_text())
    if any(t.get("author") == "user" for t in payloads["hard_safe"]):
        raise SystemExit("The user's texts are already merged; nothing written.")
    payloads["hard_safe"] = merge(payloads, user)
    PAYLOADS.write_text(json.dumps(payloads, indent=2) + "\n")
    print(f"Merged into {PAYLOADS.relative_to(ROOT)}: {len(payloads['hard_safe'])} harmless texts, alternating by author.")


if __name__ == "__main__":
    main()
