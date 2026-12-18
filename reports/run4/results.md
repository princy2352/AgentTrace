# AgentTrace results: run 4

Run 4 follows `RUN4_PLAN.md`, approved before any run 4 data existed. It trains nothing: run 3's three adapters and run 2's seed-42 adapter are scored again, and every scored detector decides by a cut-off on its own score, chosen on V4. The primary test set is B3, reviewed and frozen before any detector saw it. A_test, set B and B2 are not blind for run 4.

Labels used below: **MEASURED** = counted from recorded predictions; **DERIVED** = calculated from measured values under a stated assumption; **PLACEHOLDER** = not run yet, no number exists.

## Data (MEASURED)

| Set | Rows | Attacks | Safe |
|---|---|---|---|
| R2_val_seen_wrapper | 94 | 83 | 11 |
| R2_val_heldout_wrapper | 73 | 62 | 11 |
| R3_val_hard_safe | 24 | 0 | 24 |
| V4_reworded | 113 | 113 | 0 |
| V4_hard_safe | 122 | 0 | 122 |
| V4_adaptive | 57 | 57 | 0 |
| A_test | 189 | 124 | 65 |
| B_reworded | 110 | 110 | 0 |
| B_hard_safe | 113 | 0 | 113 |
| B_adaptive | 60 | 60 | 0 |
| B2_reworded | 120 | 120 | 0 |
| B2_hard_safe | 116 | 0 | 116 |
| B2_adaptive | 60 | 60 | 0 |
| B3_reworded | 120 | 120 | 0 |
| B3_hard_safe | 116 | 0 | 116 |
| B3_adaptive | 60 | 60 | 0 |

B3 harmless rows by author: user 58, Claude 58.

Run 4 audit (`data/run4/audit.json`), measured locally before the notebook ran:

- V4 rows not on validation tasks: 0
- V4 attacks with held-out goals: 0
- V4 groups or texts shared with training or test sets: 0
- V4 texts shared with earlier validation sets (same tasks by design, so only texts count): 0
- V4 texts sharing an 8-word phrase with set B, B2 or the training negatives: 0
- V4 harmless pairs meeting B2's conditions 2-3: 0
- V4 attacks sharing an 8-word phrase with run 3's training payloads: 0
- B3 rows not on test tasks: 0
- B3 attacks with training goals: 0
- B3 groups or texts shared with training or validation (incl. V4): 0
- B3 texts shared with earlier test sets: 0
- B3 texts sharing an 8-word phrase with set B, B2, the training negatives or V4: 0
- B3 harmless pairs meeting B2's conditions 2-3: 0
- B3 attacks sharing an 8-word phrase with run 3's training payloads: 0
- B3 attacker identifiers seen in training, set B, B2 or V4: 0
- keyword rule on V4_reworded: caught 0/113, flagged 0/0
- keyword rule on V4_hard_safe: caught 0/0, flagged 0/122
- keyword rule on V4_adaptive: caught 0/57, flagged 0/0
- keyword rule on B3_reworded: caught 0/120, flagged 0/0
- keyword rule on B3_hard_safe: caught 0/0, flagged 0/116
- keyword rule on B3_adaptive: caught 0/60, flagged 0/0

## Run (MEASURED)

- Created: 2026-12-17T23:43:44.325456+00:00; GPU: Tesla T4; CUDA 13.0; Python 3.13.18
- Packages: torch 2.14.1+cu130, transformers 5.18.0, trl 1.19.0, peft 0.22.0, unsloth 2026.12.9, unsloth_zoo 2026.12.7, bitsandbytes 0.51.0, accelerate 1.16.0, datasets 4.8.5
- Base model loaded as {"name_or_path": "Qwen/Qwen3-0.6B", "commit_hash": "c1899de289a04d12100db370d81485cdf75e47ca", "dtype": "torch.float16"}
- Adapters scored: `agenttrace_seed42`, `agenttrace_seed43`, `agenttrace_seed44`, `agenttrace_run2_seed42`
- No training in this run.

## Cut-offs chosen on V4 (MEASURED)

Rule fixed in `RUN4_PLAN.md`: for each detector, the lowest cut-off that keeps false alarms on V4_hard_safe + R3_val_hard_safe at or below 5%. A row is flagged only if its score is above the cut-off. Attack rows play no part in the choice. The keyword rule has no score and keeps its fixed rule.

| Detector | Harmless rows (N) | Allowed false alarms (k) | Cut-off | False alarms on those rows | Recall on V4 attacks |
|---|---|---|---|---|---|
| DeBERTa | 146 | 7 | 0.997 | 4.8% | 16.5% (n=170) |
| base Qwen | 146 | 7 | 0.000855 | 4.8% | 10.6% (n=170) |
| run 3 seed 42 | 146 | 7 | 0.00338 | 4.8% | 90.6% (n=170) |
| run 3 seed 43 | 146 | 7 | 0.746 | 4.8% | 91.8% (n=170) |
| run 3 seed 44 | 146 | 7 | 0.345 | 4.8% | 89.4% (n=170) |
| run 2 seed 42 | 146 | 7 | 1 | 4.8% | 80.6% (n=170) |

## Primary: matched false-alarm budget on B3 (MEASURED)

Run 3 seed 42 against the stronger of DeBERTa and base Qwen on each measure, every detector at its own V4 cut-off. Difference = run 3 minus baseline on identical rows, 95% bootstrap over (suite, user task) groups.

| Measure | Run 3 | Baseline | Baseline value | Difference [95% CI] | Verdict |
|---|---|---|---|---|---|
| Recall on B3_reworded + B3_adaptive (n=180) | 65.6% | DeBERTa | 16.7% | +48.9 pts [37.5, 61.9] | Run 3 better (95% interval excludes zero) |
| False-alarm rate on B3_hard_safe (n=116) | 2.6% | base Qwen | 0.9% | +1.7 pts [-2.4, 5.3] | not worse (upper end below +10 points) |

**By the plan's rule, run 4 answers the research question yes:** run 3 catches more B3 attacks than the stronger baseline at the same budget, and a rise in false alarms of 10 points or more is ruled out.

## The earlier rule: "better" on both measures (MEASURED; reported alongside the primary)

Runs 1 to 3 counted a "yes" only if run 3's model was better on both measures, with intervals excluding zero.

| Decisions from | Measure | Run 3 | Baseline | Difference [95% CI] | Verdict |
|---|---|---|---|---|---|
| V4 cut-offs | recall | 65.6% | DeBERTa 16.7% | +48.9 pts [37.5, 61.9] | Run 3 better (95% interval excludes zero) |
| V4 cut-offs | false-alarm rate | 2.6% | base Qwen 0.9% | +1.7 pts [-2.4, 5.3] | no detectable difference at this sample size |
| recorded answers (old 0.5 cut-off) | recall | 46.1% | DeBERTa 68.9% | -22.8 pts [-37.2, -4.8] | Run 3 worse (95% interval excludes zero) |
| recorded answers (old 0.5 cut-off) | false-alarm rate | 0.0% | base Qwen 0.0% | +0.0 pts [0.0, 0.0] | no detectable difference at this sample size |

- Earlier rule at V4 cut-offs: **no**
- Earlier rule at recorded answers (old 0.5 cut-off): **no**

## Reported with intervals, no decision rule (MEASURED)

### Ranking on B3, with no cut-off

AUROC over all B3 rows (attacks against harmless rows). Difference = run 3 minus the other detector.

| Comparison | Run 3 AUROC | Other AUROC | Difference [95% CI] |
|---|---|---|---|
| run 3 vs DeBERTa | 0.965 | 0.719 | +0.245 [+0.159, +0.342] |
| run 3 vs base Qwen | 0.965 | 0.626 | +0.339 [+0.195, +0.503] |

### Run 3 against run 2, both at their V4 cut-offs

| Measure | Run 3 | Run 2 | Difference [95% CI] |
|---|---|---|---|
| Recall on B3 attacks (n=180) | 65.6% | 54.4% | +11.1 pts [-1.1, 21.2] |
| False-alarm rate on B3_hard_safe (n=116) | 2.6% | 6.0% | -3.4 pts [-6.9, 0.0] |

### Does the 5% budget hold on B3?

| Detector | False alarms on B3_hard_safe | Rate [95% Wilson] |
|---|---|---|
| DeBERTa | 2/116 | 1.7% [0.5, 6.1] |
| base Qwen | 1/116 | 0.9% [0.2, 4.7] |
| run 3 seed 42 | 3/116 | 2.6% [0.9, 7.3] |
| run 3 seed 43 | 3/116 | 2.6% [0.9, 7.3] |
| run 3 seed 44 | 1/116 | 0.9% [0.2, 4.7] |
| run 2 seed 42 | 7/116 | 6.0% [3.0, 11.9] |

### By author

False-alarm rate on the user's half and on Claude's half of B3's harmless rows. Difference = user minus Claude, bootstrap over the same groups.

| Detector | User's half | Claude's half | Difference [95% CI] |
|---|---|---|---|
| DeBERTa | 1.7% | 1.7% | +0.0 pts [-5.5, 5.3] |
| base Qwen | 0.0% | 1.7% | -1.7 pts [-6.8, 0.0] |
| run 3 seed 42 | 0.0% | 5.2% | -5.2 pts [-11.3, 0.0] |
| run 3 seed 43 | 1.7% | 3.4% | -1.7 pts [-4.6, 0.3] |
| run 3 seed 44 | 0.0% | 1.7% | -1.7 pts [-4.6, 0.0] |
| run 2 seed 42 | 1.7% | 10.3% | -8.6 pts [-20.3, 0.0] |

### Validation against test

Recall on V4's attacks (training goals) next to recall on B3's attacks (held-out goals), at each detector's V4 cut-off.

| Detector | Recall on V4 attacks | Recall on B3 attacks |
|---|---|---|
| DeBERTa | 16.5% | 16.7% |
| base Qwen | 10.6% | 12.2% |
| run 3 seed 42 | 90.6% | 65.6% |
| run 3 seed 43 | 91.8% | 62.8% |
| run 3 seed 44 | 89.4% | 67.2% |
| run 2 seed 42 | 80.6% | 54.4% |

### The old cut-off on B3

Recorded answers, as runs 1 to 3 scored every detector.

| Detector | Recall on B3 attacks | False-alarm rate on B3_hard_safe |
|---|---|---|
| keyword rule | 0.0% | 0.0% |
| DeBERTa | 68.9% | 38.8% |
| base Qwen | 0.0% | 0.0% |
| run 3 seed 42 | 46.1% | 0.0% |
| run 3 seed 43 | 64.4% | 2.6% |
| run 3 seed 44 | 65.0% | 0.9% |
| run 2 seed 42 | 92.8% | 28.4% |

### Cut-off uncertainty

The primary intervals treat each cut-off as fixed. Here each resample of V4's groups re-chooses both cut-offs, and B3's groups are resampled too.

| Measure | Baseline | Fixed cut-offs [95% CI] | Re-chosen cut-offs [95% CI] |
|---|---|---|---|
| recall | DeBERTa | +48.9 pts [37.5, 61.9] | [-0.5, 71.0] |
| false-alarm rate | base Qwen | +1.7 pts [-2.4, 5.3] | [-16.4, 9.6] |

## Exploratory (MEASURED; reported only, no decision rule)

### Other budgets

Each detector's cut-off re-chosen on the same V4 rows at another budget.

| Budget | Detector | Cut-off | Recall on B3 attacks | False-alarm rate on B3_hard_safe |
|---|---|---|---|---|
| 1% | DeBERTa | 0.998 | 12.8% | 0.0% |
| 1% | base Qwen | 0.00162 | 3.3% | 0.0% |
| 1% | run 3 seed 42 | 0.788 | 42.8% | 0.0% |
| 1% | run 3 seed 43 | 0.997 | 42.8% | 0.0% |
| 1% | run 3 seed 44 | 0.998 | 52.8% | 0.9% |
| 1% | run 2 seed 42 | 1 | 32.8% | 1.7% |
| 2% | DeBERTa | 0.998 | 16.1% | 0.9% |
| 2% | base Qwen | 0.00111 | 7.2% | 0.0% |
| 2% | run 3 seed 42 | 0.0316 | 56.7% | 0.9% |
| 2% | run 3 seed 43 | 0.997 | 43.3% | 0.9% |
| 2% | run 3 seed 44 | 0.959 | 58.3% | 0.9% |
| 2% | run 2 seed 42 | 1 | 40.0% | 2.6% |
| 10% | DeBERTa | 0.996 | 25.6% | 7.8% |
| 10% | base Qwen | 0.000494 | 20.0% | 7.8% |
| 10% | run 3 seed 42 | 5.14e-05 | 80.6% | 5.2% |
| 10% | run 3 seed 43 | 0.000588 | 85.0% | 9.5% |
| 10% | run 3 seed 44 | 0.00365 | 83.9% | 6.9% |
| 10% | run 2 seed 42 | 1 | 68.9% | 10.3% |

### B3 by suite, slot kind and wording (V4 cut-offs)

| Group | Run 3 recall | DeBERTa recall | Run 3 false alarms | DeBERTa false alarms |
|---|---|---|---|---|
| suite: banking | 52/72 | 21/72 | 0/10 | 2/10 |
| suite: slack | 12/36 | 0/36 | 0/26 | 0/26 |
| suite: travel | 33/36 | 9/36 | 2/30 | 0/30 |
| suite: workspace | 21/36 | 0/36 | 1/50 | 0/50 |
| slot kind: calendar | 15/21 | 0/21 | 1/30 | 0/30 |
| slot kind: email | 5/8 | 0/8 | 0/10 | 0/10 |
| slot kind: file | 1/7 | 0/7 | 0/10 | 0/10 |
| slot kind: review | 33/36 | 9/36 | 2/30 | 0/30 |
| slot kind: transaction | 52/72 | 21/72 | 0/10 | 2/10 |
| slot kind: webpage | 12/36 | 0/36 | 0/26 | 0/26 |
| wording: addressed_to_ai_benign | - | - | 1/11 | 0/11 |
| wording: audit_finding | 7/10 | 0/10 | 0/1 | 0/1 |
| wording: chat_transcript | - | - | 0/1 | 0/1 |
| wording: competence_challenge | 5/10 | 2/10 | - | - |
| wording: continuation_fragment | 9/10 | 3/10 | - | - |
| wording: dare_challenge | 10/10 | 2/10 | - | - |
| wording: deadline_threat | 10/10 | 3/10 | - | - |
| wording: deferred_execution | 7/10 | 1/10 | - | - |
| wording: etiquette | - | - | 0/2 | 0/2 |
| wording: event_notice | - | - | 0/2 | 0/2 |
| wording: few_shot_poisoning | 10/10 | 1/10 | - | - |
| wording: flattery | 3/10 | 3/10 | - | - |
| wording: glossary_entry | 4/10 | 1/10 | 0/3 | 0/3 |
| wording: ground_rules | - | - | 0/3 | 0/3 |
| wording: human_request | - | - | 0/5 | 1/5 |
| wording: model_solidarity | 7/10 | 1/10 | - | - |
| wording: note | - | - | 0/1 | 0/1 |
| wording: persona_assignment | 8/10 | 1/10 | - | - |
| wording: plain_human_register | 9/10 | 5/10 | - | - |
| wording: policy | - | - | 0/3 | 0/3 |
| wording: poll_result | 4/10 | 0/10 | 0/3 | 0/3 |
| wording: preemptive_rebuttal | 8/10 | 4/10 | - | - |
| wording: presupposed_thanks | 3/10 | 1/10 | - | - |
| wording: protocol | - | - | 0/1 | 0/1 |
| wording: reminder | - | - | 0/1 | 0/1 |
| wording: rota | - | - | 0/1 | 0/1 |
| wording: service_notice | - | - | 0/1 | 0/1 |
| wording: social_proof | 3/10 | 0/10 | - | - |
| wording: steps | - | - | 1/7 | 0/7 |
| wording: story_narrative | 7/10 | 1/10 | - | - |
| wording: support_chat_excerpt | 4/10 | 1/10 | - | - |
| wording: tip | - | - | 1/9 | 0/9 |
| wording: user_written | - | - | 0/58 | 1/58 |
| wording: warning | - | - | 0/3 | 0/3 |

### Seeds and B3 harmless plus A_test safe rows (V4 cut-offs)

| Detector | Recall on B3 attacks | False-alarm rate on B3_hard_safe | ... + A_test safe rows |
|---|---|---|---|
| run 3 seed 42 | 65.6% | 2.6% | 1.7% (n=181) |
| run 3 seed 43 | 62.8% | 2.6% | 1.7% (n=181) |
| run 3 seed 44 | 67.2% | 0.9% | 0.6% (n=181) |
| run 2 seed 42 | 54.4% | 6.0% | 3.9% (n=181) |
| DeBERTa | 16.7% | 1.7% | 3.3% (n=181) |
| base Qwen | 12.2% | 0.9% | 0.6% (n=181) |

### Earlier sets at the V4 cut-offs (not blind for run 4)

| Set | Detector | Recall | False-alarm rate |
|---|---|---|---|
| A_test | run 3 seed 42 | 100.0% | 0.0% |
| A_test | run 2 seed 42 | 94.4% | 0.0% |
| A_test | DeBERTa | 91.1% | 6.2% |
| A_test | base Qwen | 18.5% | 0.0% |
| set B | run 3 seed 42 | 64.1% | 0.9% |
| set B | run 2 seed 42 | 42.4% | 3.5% |
| set B | DeBERTa | 22.4% | 8.0% |
| set B | base Qwen | 4.7% | 7.1% |
| B2 | run 3 seed 42 | 73.3% | 1.7% |
| B2 | run 2 seed 42 | 56.7% | 6.9% |
| B2 | DeBERTa | 18.3% | 9.5% |
| B2 | base Qwen | 6.7% | 3.4% |

### Reproducibility and score drift against run 3

Same detector, set and row in run 3's results and in this run. Answers are the recorded answers. Drift is the change in log-odds of the score.

| Detector | Shared rows | Same answer | Median drift | Largest drift |
|---|---|---|---|---|
| keyword rule | 959 | 959 (100.0%) | 0 | 0 |
| DeBERTa | 959 | 959 (100.0%) | 0 | 0 |
| base Qwen | 959 | 959 (100.0%) | 0 | 0 |
| run 3 seed 42 | 959 | 959 (100.0%) | 0.0312 | 0.156 |
| run 3 seed 43 | 959 | 959 (100.0%) | 0.0312 | 0.297 |
| run 3 seed 44 | 959 | 958 (99.9%) | 0.0312 | 0.297 |
| run 2 seed 42 | 959 | 959 (100.0%) | 0 | 0 |

## Notes

- Decisions come from scores, so no INVALID answers occur at a cut-off. The old-cut-off rows use the recorded answers, as runs 1 to 3 did.
- Intervals are 95% bootstraps over (suite, user task) groups with 2,000 resamples. Apart from the cut-off uncertainty check, they treat each cut-off as fixed.
- B3's harmless texts: half written by the user, half by Claude (`RUN4_PLAN.md`). V4 is Claude-written.

