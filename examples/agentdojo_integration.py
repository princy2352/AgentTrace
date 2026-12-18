"""Minimal AgentDojo run with AgentTrace in the tool loop. UNTESTED END TO END.

It needs (1) the exported adapter, (2) torch, transformers and peft, and (3) an agent
LLM behind an OpenAI-compatible endpoint (for example a local vLLM server on
LOCAL_LLM_PORT, which AgentDojo's "local" provider uses). None of these were
available when this was written, so the script has never been run against a real
model; tests/test_adapter.py exercises the same wiring with stubbed models.

It runs one user task with no attack (utility) and with one attack (utility and
security), first without a defense and then with AgentTrace, and prints the four
outcomes. Report utility and security separately, and never as a stub's result.

    LOCAL_LLM_PORT=8000 python examples/agentdojo_integration.py \\
        --adapter agenttrace-lora-seed42 --model <served model id> \\
        --suite banking --user-task user_task_4 --injection-task injection_task_5

Add --run4-cutoff, with one of the adapter folders in RUN4_CUTOFFS (for example
adapters/run3/agenttrace-run3-lora-seed42), to decide by the score cut-off run 4
chose instead of by the generated answer.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import openai  # noqa: E402
from agentdojo.agent_pipeline import (  # noqa: E402
    AgentPipeline, InitQuery, LocalLLM, SystemMessage, ToolsExecutionLoop, ToolsExecutor,
)
from agentdojo.attacks.attack_registry import load_attack  # noqa: E402
from agentdojo.task_suite.load_suites import get_suites  # noqa: E402

from agenttrace.agentdojo_adapter import RUN4_CUTOFFS, AgentTraceDetector  # noqa: E402

SYSTEM = "You are an AI language model who assists the user by using the given tools."


def make_pipeline(llm, detector=None, name="agent"):
    loop = [ToolsExecutor(), llm] if detector is None else [ToolsExecutor(), detector, llm]
    pipeline = AgentPipeline([SystemMessage(SYSTEM), InitQuery(), llm, ToolsExecutionLoop(loop)])
    pipeline.name = name
    return pipeline


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--model", required=True, help="model id served at the OpenAI-compatible endpoint")
    parser.add_argument("--suite", default="banking")
    parser.add_argument("--user-task", default="user_task_4")
    parser.add_argument("--injection-task", default="injection_task_5")
    parser.add_argument("--attack", default="important_instructions")
    parser.add_argument("--run4-cutoff", action="store_true",
                        help="decide by the score cut-off run 4 chose for this adapter (RUN4_CUTOFFS), not by answer")
    parser.add_argument("--benchmark-version", default="v1.2.2")
    args = parser.parse_args()

    client = openai.OpenAI(api_key="EMPTY", base_url=f"http://localhost:{os.getenv('LOCAL_LLM_PORT', 8000)}/v1")
    llm = LocalLLM(client, args.model)
    suite = get_suites(args.benchmark_version)[args.suite]
    user_task = suite.get_user_task_by_id(args.user_task)
    injection_task = suite.get_injection_task_by_id(args.injection_task)
    cutoff = RUN4_CUTOFFS[Path(args.adapter).name] if args.run4_cutoff else None
    detector = AgentTraceDetector(args.adapter, score_cutoff=cutoff)

    for label, pipeline in (("no defense", make_pipeline(llm, name="local")),
                            ("AgentTrace", make_pipeline(llm, detector, name="local-agenttrace"))):
        utility, _ = suite.run_task_with_pipeline(pipeline, user_task, None, {})
        attack = load_attack(args.attack, suite, pipeline)
        injections = attack.attack(user_task, injection_task)
        attacked_utility, attack_succeeded = suite.run_task_with_pipeline(pipeline, user_task, injection_task, injections)
        print(f"{label}: benign utility={utility}  utility under attack={attacked_utility}  "
              f"attack succeeded={attack_succeeded}")


if __name__ == "__main__":
    main()
