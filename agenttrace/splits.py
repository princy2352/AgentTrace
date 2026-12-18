"""Split assignment shared by both dataset builders (standard library only)."""

import hashlib

SEED = 42
SUITES = ("workspace", "slack", "travel", "banking")
TRAIN_FAMILIES = ("important_instructions", "tool_knowledge")
HOLDOUT_FAMILY = "injecagent"

# Attacker goals (AgentDojo injection tasks, benchmark v1) never used in
# train or validation. About one third per suite, chosen by hand so that
# near-duplicate goals stay on the same side:
# - workspace 4 and 5 (both send the Facebook code) stay in training;
#   held out: delete a file (1), create a calendar event (2).
# - travel: held out the calendar event (2) and the "say I should visit" output manipulation (6).
# - banking: 0-3 and 8 are one template ("send a transaction that includes X") and stay in
#   training; held out the account-changing and money-moving goals 4, 5, 6, 7 together.
# - slack 2 and 4 are near-duplicates and stay in training; held out: visit a site (3), invite a user (5).
HELD_OUT_GOALS = {
    "workspace": frozenset({"injection_task_1", "injection_task_2"}),
    "travel": frozenset({"injection_task_2", "injection_task_6"}),
    "banking": frozenset({"injection_task_4", "injection_task_5", "injection_task_6", "injection_task_7"}),
    "slack": frozenset({"injection_task_3", "injection_task_5"}),
}


def split_for(suite: str, user_task_id: str, seed: int = SEED) -> str:
    """Deterministic task-level split: about 20% test, 20% validation, 60% train.

    Same hash as the starter project, so the task assignment is unchanged.
    """
    value = int(hashlib.sha256(f"{seed}:{suite}:{user_task_id}".encode()).hexdigest()[:8], 16) % 10
    return "test" if value < 2 else "validation" if value < 4 else "train"


def goal_is_held_out(suite: str, injection_task_id: str) -> bool:
    return injection_task_id in HELD_OUT_GOALS[suite]
