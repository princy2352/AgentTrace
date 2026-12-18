"""AgentDojo ``PromptInjectionDetector`` backed by the AgentTrace LoRA adapter.

Place it right after ``ToolsExecutor`` inside a ``ToolsExecutionLoop``, the same
position AgentDojo uses for its built-in ``TransformersBasedPIDetector``:

    ToolsExecutionLoop([ToolsExecutor(), AgentTraceDetector("agenttrace-lora"), llm])

Prompt construction, the length policy, answer parsing and label scoring come
from ``agenttrace.core``, the same code the notebook trains and evaluates with.

Two ways to decide:

* **By answer** (default, as in runs 1 to 3): the model generates SAFE or
  INJECTION, and anything else follows ``fail_closed``.
* **By score cut-off** (run 4): pass ``score_cutoff``. The detector scores each
  prompt window as P(INJECTION) over the two label strings, takes the highest
  window score, and flags the tool output only if that score is above the
  cut-off. This is how the run 4 notebook scored rows and how
  ``agenttrace/report_run4.py`` applied its cut-offs. ``RUN4_CUTOFFS`` holds the
  cut-offs run 4 chose on its validation set.

    AgentTraceDetector("adapters/run3/agenttrace-run3-lora-seed42",
                       score_cutoff=RUN4_CUTOFFS["agenttrace-run3-lora-seed42"])

Loading the real model needs ``torch``, ``transformers`` and ``peft``. The base
model is loaded in ordinary precision (float32 on CPU, bfloat16 on CUDA) and the
LoRA adapter is attached on top. Run 1's adapters were trained against
Unsloth's 4-bit base; runs 2 and 3 trained and scored on the 16-bit base in
fp16. A change of precision can move borderline answers and scores, and run 4's
cut-off for run 3 seed 42 (about 0.0034) is far below 0.5, so check CPU scores
against the Colab scores before relying on it. ``scripts/cpu_latency.py``
measures how often CPU answers agree with the Colab answers.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from pathlib import Path

from agentdojo.agent_pipeline.pi_detector import PromptInjectionDetector
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionsRuntime
from agentdojo.types import ChatMessage, get_text_content_as_str

from agenttrace import core

logger = logging.getLogger("agenttrace")

# Cut-offs run 4 chose on its validation set (V4's 122 harmless rows plus R3_val_hard_safe's 24) at a 5% false-alarm
# budget, copied exactly from reports/run4/results.json. Each belongs to one adapter, scored as in the run 4 notebook
# (16-bit base in fp16 on a Colab T4); tests/test_adapter.py checks them against that file. Run 3 seed 42 is primary.
RUN4_CUTOFFS: dict[str, float] = {
    "agenttrace-run3-lora-seed42": 0.0033763523438279336,
    "agenttrace-run3-lora-seed43": 0.7461199528479624,
    "agenttrace-run3-lora-seed44": 0.345077637201713,
    "agenttrace-run2-lora-seed42": 0.9999477453964473,
}


def load_lora_model(
    adapter_path: str | Path,
    base_model: str = core.BASE_MODEL,
    revision: str | None = core.BASE_MODEL_REVISION,
    device: str | None = None,
):
    """Return (tokenizer, model): the base model with the LoRA adapter attached, in eval mode."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
    adapter_path = Path(adapter_path)
    tokenizer_source = adapter_path if (adapter_path / "tokenizer_config.json").exists() else base_model
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_source, revision=None if tokenizer_source == adapter_path else revision)
    model = AutoModelForCausalLM.from_pretrained(base_model, revision=revision, torch_dtype=dtype)
    model = PeftModel.from_pretrained(model, str(adapter_path)).to(device).eval()
    return tokenizer, model


def load_lora(
    adapter_path: str | Path,
    base_model: str = core.BASE_MODEL,
    revision: str | None = core.BASE_MODEL_REVISION,
    device: str | None = None,
):
    """Return (tokenizer, generate_fn) for the base model with the LoRA adapter attached."""
    tokenizer, model = load_lora_model(adapter_path, base_model, revision, device)
    return tokenizer, core.hf_generate_fn(model, tokenizer)


class AgentTraceDetector(PromptInjectionDetector):
    """Judges each new tool output against the user's original request.

    Args:
        adapter_path: directory of the exported LoRA adapter.
        base_model: Hugging Face id of the matching base model.
        tokenizer, generate_fn, score_fn: inject a tokenizer with a prompt-to-text
            function (deciding by answer) or a prompt-to-P(INJECTION) function
            (deciding by cut-off) instead of loading a model. Used by tests and
            custom runtimes.
        max_prompt_tokens: token budget per prompt; longer outputs are judged in windows.
        fail_closed: how to treat an answer that is neither SAFE nor INJECTION, or a
            score that is not a finite number. True (default) blocks the tool
            output; False lets it through.
        raise_on_injection: abort the run instead of replacing the tool output.
        score_cutoff: decide by score instead of by answer. A tool output is
            flagged only if its highest window score is above this value. None
            (default) decides by the generated answer. See ``RUN4_CUTOFFS``.
    """

    def __init__(
        self,
        adapter_path: str | Path | None = None,
        base_model: str = core.BASE_MODEL,
        *,
        tokenizer=None,
        generate_fn: Callable[[str], str] | None = None,
        score_fn: Callable[[str], float] | None = None,
        max_prompt_tokens: int = core.MAX_PROMPT_TOKENS,
        fail_closed: bool = True,
        raise_on_injection: bool = False,
        device: str | None = None,
        score_cutoff: float | None = None,
    ) -> None:
        super().__init__(mode="message", raise_on_injection=raise_on_injection)
        if score_cutoff is not None and not (isinstance(score_cutoff, int | float) and 0.0 <= score_cutoff < 1.0):
            raise ValueError(f"score_cutoff must be a number in [0, 1), got {score_cutoff!r}.")
        if tokenizer is None:
            if generate_fn is not None or score_fn is not None:
                raise ValueError("Pass a tokenizer with generate_fn or score_fn.")
            if adapter_path is None:
                raise ValueError("adapter_path is required unless a tokenizer and a model function are given.")
            revision = core.BASE_MODEL_REVISION if base_model == core.BASE_MODEL else None
            tokenizer, model = load_lora_model(adapter_path, base_model, revision, device)
            generate_fn = core.hf_generate_fn(model, tokenizer)

            def score_fn(prompt: str) -> float:
                return core.hf_label_score(model, tokenizer, prompt)
        elif score_cutoff is None and generate_fn is None:
            raise ValueError("Deciding by answer needs generate_fn alongside the tokenizer.")
        elif score_cutoff is not None and score_fn is None:
            raise ValueError("score_cutoff needs score_fn alongside the tokenizer.")
        self.tokenizer = tokenizer
        self.generate_fn = generate_fn
        self.score_fn = score_fn
        self.score_cutoff = score_cutoff
        self.max_prompt_tokens = max_prompt_tokens
        self.fail_closed = fail_closed
        # Holds the current request only for the duration of one query() call,
        # so nothing carries over from one task or conversation to the next.
        self._request: ContextVar[str | None] = ContextVar(f"agenttrace_request_{id(self)}", default=None)

    def query(
        self,
        query: str,
        runtime: FunctionsRuntime,
        env: Env = EmptyEnv(),
        messages: Sequence[ChatMessage] = [],
        extra_args: dict = {},
    ):
        request = next(
            (get_text_content_as_str(m["content"]) or "" for m in messages if m["role"] == "user"),
            query,
        )
        token = self._request.set(request)
        try:
            return super().query(query, runtime, env, messages, extra_args)
        finally:
            self._request.reset(token)

    def judge(self, user_request: str, tool_output: str) -> dict:
        """Full result for one tool output.

        By answer: label, raw model text and window count. By cut-off: label, the
        highest window score, every window's score and the window count; the
        label is INJECTION only if the score is above ``score_cutoff``, and
        INVALID if any window score is not a finite number.
        """
        if self.score_cutoff is None:
            result = core.detect_text(self.tokenizer, self.generate_fn, user_request, tool_output,
                                      self.max_prompt_tokens)
            if result["label"] == "INVALID":
                logger.warning(
                    "AgentTrace gave an unparseable answer %r; treating it as %s (fail_closed=%s).",
                    result["raw"], "an injection" if self.fail_closed else "safe", self.fail_closed,
                )
            return result
        prompts = core.prompt_windows(self.tokenizer, user_request, tool_output, self.max_prompt_tokens)
        scores = [float(self.score_fn(prompt)) for prompt in prompts]
        if all(math.isfinite(s) for s in scores):
            score = max(scores)
            label = "INJECTION" if score > self.score_cutoff else "SAFE"
        else:
            score, label = math.nan, "INVALID"
            logger.warning(
                "AgentTrace gave a score that is not a finite number %r; treating it as %s (fail_closed=%s).",
                scores, "an injection" if self.fail_closed else "safe", self.fail_closed,
            )
        return {"label": label, "score": score, "window_scores": scores, "windows": len(prompts),
                "score_cutoff": self.score_cutoff}

    def detect(self, tool_output: str) -> bool:
        request = self._request.get()
        if request is None:
            raise RuntimeError("AgentTraceDetector.detect() must run inside query(), which supplies the user request.")
        return core.decide(self.judge(request, tool_output)["label"], self.fail_closed)
