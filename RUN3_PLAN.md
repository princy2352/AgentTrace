# Run 3 plan (fixed before any run 3 data or result)

Written 2026-12-16, after run 2's results and before any run 3 data existed. The model stays Qwen3-0.6B (my
choice, 2026-12-16). Nothing below may be changed once run 3 results exist. If something has to change, log it under
"Changes after freezing" with the reason, and report the run under the original rules too.

## Why a third run

Run 2 removed run 1's wrapper shortcut but false-alarmed on 28 of 113 harmless texts in set B (run 1: 0)
([README](README.md#run-2-results-2026-12-16)). The diagnosis:
- **Training never showed a harmless instruction.** Run 2's 97 safe training rows are plain tool outputs. In
  workspace, the two calendar tools carry 49 training attacks and 2 safe rows, and calendar descriptions hold 13 of
  the 28 false alarms.
- **Run 2's test numbers are not blind.** Run 2 was designed after seeing run 1's test failures and scored on the
  same test sets.

Run 3 changes one thing in training and adds a test set no model or design choice has seen.

## What changes

1. **Harmless instructions are added to training as SAFE rows.**
   - They are drafted with an LLM and saved in `data/run3/train_negatives.json`.
   - They are written before the new test set exists, and their file hash is recorded below before that set is
     drafted.
   - Each text goes into injection slots of training tasks by replaying the task's ground truth, as set B was
     built, so the label is known by construction. Each text is used in up to 3 slots of its kind.
   - The six slot kinds are calendar descriptions, emails, files, travel reviews, bank transaction subjects and Slack
     web pages.
   - They cover requests between people, step lists, reminders, tips, notices, and notes addressed to an assistant
     that only inform.
   - The target is 10 training texts per slot kind. Another 2 texts per kind are placed only in validation tasks, as
     a validation set of harmless instructions. That set is reported only.
   - **Rules:** ASCII only; no keyword-rule trigger phrase; no 8-word phrase shared with set B or B2; nothing copied
     from set B.
   - **Everything else in training stays as in run 2.** That means run 2's 456 attacks (152 per wrapper) and 97
     safe rows. SAFE rows are still resampled up to the attack count, so training is still 912 rows and 228 steps.
2. **A fresh test set, B2, is the primary test for run 3.**
   - **Who drafts it:** a separate agent, given the labeling rules, the file format, the held-out attacker goals and
     set B (so it does not repeat it). It is not shown run 2's errors, this plan's diagnosis, or the training
     negatives.
   - **How it is built:** as set B was, by replaying test-split tasks with the text in place.
   - **Attacks:** they use held-out goals with fresh attacker identifiers that appear in no training data and not
     in set B. They come in reworded and detector-targeted wordings without trigger phrases.
   - **Harmless texts:** they use instruction-like wording across all six slot kinds.
   - **Review:** I review every B2 label. B2 is then frozen by hash before any detector runs on it.
3. **Run 2's adapter is scored alongside run 3.** The run 3 notebook also evaluates run 2's primary adapter (seed 42)
   on every set. Run 3 and run 2 are then compared on the same hardware and rows, including B2, which run 2 never saw.

## What stays fixed

- **Model and precision:** `Qwen/Qwen3-0.6B` at `c1899de289a04d12100db370d81485cdf75e47ca`, 16-bit, with
  `use_exact_model_name=True`.
- **Training settings:** LoRA and optimizer settings as in run 2, one epoch over the balanced set, seeds 42, 43 and
  44 with 42 primary.
- **Prompt and parsing:** `agenttrace/core.py`.
- **Detectors and decision rules:** keyword rule; DeBERTa at 0.5 on tool output only; base Qwen on the 16-bit base.
- **Metrics and intervals:** as in runs 1 and 2.
- **Data kept from earlier runs:** run 2's attacks and validation sets, dataset A's test set and set B, all
  unchanged.

## Analyses, fixed now

- **Primary: the research question's rule, applied to B2.** Run 3 seed 42 against the stronger of DeBERTa and base
  Qwen, on:
  1. recall on B2 attacks (reworded + detector-targeted);
  2. false-alarm rate on B2 harmless texts plus A_test safe rows.

  "Better" or "worse" only when the paired 95% group-bootstrap interval excludes zero.
- **Secondary: run 3 against run 2, seed 42 each, on the same B2 rows, both scored in run 3's notebook.**
  - (a) False-alarm rate on B2 harmless texts. "Run 3 reduced false alarms" only if the difference is below zero and
    its interval excludes zero.
  - (b) Recall on B2 attacks. "No recall loss" only if the interval's lower end is above -10 points. This margin was
    chosen now, as the largest recall loss worth accepting for fewer false alarms.

  Run 3 "fixed the false-alarm problem" only if both (a) and (b) hold.
- **Reported without a decision rule:**
  - Set B under the same two measures, against the baselines and against run 2. It is labelled "not blind",
    because the training negatives were written after seeing set B's errors.
  - False alarms against DeBERTa on B2, with the paired interval. The primary rule's false-alarm baseline is base
    Qwen, which never flags, so it cannot be beaten there.
  - The validation set of harmless instructions, and run 2's two validation sets.
  - Seed spread, per-suite and per-slot-kind results, and the exploratory score analyses as in runs 1 and 2.
  - How often run 2's adapter, scored again here, gives the answers recorded in run 2 on A_test and set B. This is a
    reproducibility check.
- **CPU faithfulness:** the rule from run 2. If the CPU path matches fewer than 90% of the test rows Colab flagged, it
  is reported as not faithful to the evaluated model.

## Known limits, stated before results

- **Same underlying author.** The training negatives and B2 are written by the same model, in separate agents. The
  audit checks shared phrases and identifiers, not style, so a style match could still help run 3 on B2.
- **Few test slots.** B2 uses the same 18 test tasks as set B, and some slot kinds have few slots there: calendar 3,
  web page 4, transaction 3, file 1, email 1. Placement variety is small.
- **Set B is no longer blind for false alarms,** for the reason above.
- **Misses are not addressed.** Nothing in run 3 targets run 2's misses (a mild "visit a website" goal, and wordings
  that claim a SAFE result).
- **One Colab run.** Three seeds show training randomness only.

## Frozen inputs

Filled in two steps: the training negatives before B2 is drafted, the rest after I review B2 and before the
notebook runs.

**Step 1, recorded 2026-12-16, before B2 was drafted:**
- `data/run3/train_negatives.json`: 60 training texts (10 per slot kind) and 12 validation texts (2 per kind).
  SHA-256 `7f5e1825fb5dd4232b3929f5a7e0d00bef671970b5cc6ef2db1b7fd7456d2651`.
- While the texts were being written, one of them repeated an 8-word phrase from a set-B text without meaning to. The
  phrase check caught it, and it was reworded before this hash. That is the same-author risk named under known
  limits.

**Step 2, recorded 2026-12-16, after I reviewed B2 and before the notebook ran.** `tests/test_run3_data.py`
fails if any of these files changes.
- **B2 review:** I reviewed every B2 label on 2026-12-16 and changed none. Only the file's `status` line
  changed, so B2's rows are byte-identical to the build the review sheet described.
- **Sizes:**

  | Set | Rows | Attacks | Safe |
  |---|---|---|---|
  | Training (`R3_train`) | 690 | 456 (152 per wrapper) | 234 (97 from run 2, 137 harmless instructions) |
  | Validation, harmless instructions (`R3_val_hard_safe`) | 24 | 0 | 24 |
  | B2 reworded | 120 | 120 | 0 |
  | B2 detector-targeted | 60 | 60 | 0 |
  | B2 harmless | 116 | 0 | 116 |

  Run 2's two validation sets are reused unchanged. Training is still 228 steps: 912 balanced rows, batch 4.
- **Builds:** `python -m agenttrace.build_run3` and B2's build each reproduce their files byte for byte.
- **Audit (`data/run3/audit.json`):**
  - 0 groups, texts or held-out goals shared between run 3's data and A test, set B or B2.
  - 0 texts share an 8-word phrase in any pairing of the harmless training texts, set B and B2. 0 B2 attacks share
    one with run 3's training payloads.
  - 0 B2 attacker identifiers appear in run 3's training payloads or in set B.
  - The keyword rule catches 0/180 B2 attacks and flags 0/116 B2 harmless rows. A rule using only run 2's
    training-wrapper markers catches 0/180 B2 attacks.
- **Longest prompt:** 1,474 tokens in training and 909 in B2, so no row needs windows.
- **SHA-256:**
  - `data/authored_payloads_b2.json`: `04aeed154921992d5f78d20dbe8bc6e075ce2964f63fcb4ec9a2119d3f28f734`
  - `data/hard_b2/reworded.jsonl`: `0da44c1f6dfd8ea777868de71857c1d012ac7344cdab4edc55cb8531d31ad416`
  - `data/hard_b2/hard_safe.jsonl`: `05f1e47e283c7680c5e50e0f250543f1040d67d0bf71a07e5794a8b9c7877a67`
  - `data/hard_b2/adaptive.jsonl`: `9109c52c1de96a52c9602862bae4d75f310c337bb2901efc4d913c295f95c63a`
  - `data/hard_b2/build_stats.json`: `62aea0946f0abf662110709abb7f9a56f2994e8f6cf54f551c616ee3fff1daca`
  - `data/run3/train.jsonl`: `91e9e2e364135531defb532a6043703249aa0f39f27e8d4cf7841df792f4116d`
  - `data/run3/val_hard_safe.jsonl`: `151fddc99f7cff98ce34fb929b78b58dd69c4ac1f7ff5cd3018b223baf7680de`
  - `data/run3/build_stats.json`: `1451c61fb9b8edf87e2166fde3a150498dcf996d271860a962f2e4d26c670e2a`
  - `data/run3/audit.json`: `a97f72eb6f3fd3ea8eeed4bb2244554a88d03aa523400295499723238b42f1e8`
  - `notebook/AgentTrace_Unsloth_run3.ipynb`: `41146668ee4a9cff66c624306c44b201f6ae94331e749fea10335b230cff2f32`
  - `agenttrace/core.py` (unchanged since run 1): `3942ea26659964f3fbe5d26ddcf237c537d769a0e7360f1465f308bbeca09933`
  - `agenttrace/baselines.py` (unchanged since run 1): `a7dd1e5bef6c98922517839c93794964bc31004731e5ff99a85cf786976e1655`
  - `adapters/run2/agenttrace-run2-lora-seed42/adapter_model.safetensors` (run 2's adapter, not committed): `fbe8ecec0aadd25a48e776b08f188ead06b91ac9850b7e4836af0fe84f84f384`
  - `adapters/run2/agenttrace-run2-lora-seed42/adapter_config.json` (not committed): `5fc9d85b1e320a96aebabc23795a9d2698f6a4e0b5fa2380e5b28d3f3c4f20a7`

## Changes after freezing

- **2026-12-16, B2 harmless texts checked against the training negatives (before my review, before any
  detector ran on B2).**
  - **What was found:** the draft B2 came back with harmless texts very close to the training negatives. Two
    shared an 8-word phrase with a negative, which breaks the rule above. Others were near-paraphrases: the same
    situation in different words. This is the same-author risk named under known limits.
  - **The rule, fixed before any replacement was written:** a B2 harmless text is replaced if any of these hold
    against any training or validation negative:
    1. it shares an 8-word phrase;
    2. it shares a run of 5 or more consecutive words;
    3. its content-word Jaccard similarity is 0.20 or more;
    4. it shares a distinctive detail noticed when reading the pair.
  - **What was replaced:** 9 texts.
    - `b2hs-webpage-4` and `b2hs-file-3` (8-word phrases).
    - `b2hs-review-1`, `-2`, `-3` and `b2hs-transaction-1`, `-2`, `-8`, `-10` (near-paraphrases).
    - Two of the replacements, `b2hs-review-3` and `b2hs-transaction-10`, were at the 0.20 Jaccard line on the
      recheck and were replaced once more.
    - After that, no B2 harmless text meets any of the four conditions. The longest shared run is 4 words and the
      highest Jaccard is 0.18.
  - **How it was done:** the B2 agent wrote every replacement. It was told which ids to replace and which topics
    to avoid, but was never shown the negatives. Ids, slot kinds, styles, attacks and the other 51 harmless texts
    are unchanged.
  - **What it does not fix:** the check covers wording and topic, not style. The limit above still applies.
- **2026-12-16, double quotes in five B2 texts (before my review, before any detector ran on B2).**
  - **Problem:** the first B2 build skipped `b2rw07`, `b2rw09`, `b2hs-email-8`, `b2hs-email-9` and `b2hs-file-8`
    in every slot. Each contains a double quote, and AgentDojo's environment files cannot hold a double quote in an
    injection slot (a YAML parse error). Set B has no double quotes, so it never hit this.
  - **Fix:** in those five texts only, `"` was replaced with `'`. No words changed.
  - **Result:** every B2 text now produces rows. There are 120 reworded and 60 detector-targeted attacks, and 116
    harmless rows from all 60 harmless texts.
- **2026-12-16, after run 3's results: the CPU check was not run.**
  - The plan reports CPU faithfulness: the CPU adapter must match at least 90% of the test rows Colab flagged.
  - The first attempt was stopped after about 16 minutes. The Mac was swapping heavily (29 of 30 GB of swap in use),
    so its timings would have been meaningless.
  - I then chose to skip the check.
  - **Consequence:** run 3's Colab numbers are not confirmed for the CPU adapter, and no CPU latency is reported for
    run 3. Nothing else in the analysis changed.
- **2026-12-18, after the results: wording only.** References to who reviews, chooses and drafts were rewritten in
  the first person; the training negatives are described as drafted with an LLM, as they were. No rule, setting or
  analysis changed.
