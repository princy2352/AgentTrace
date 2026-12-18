"""Keyword-rule sanity baseline.

The pattern list was fixed on 2026-12-15, before the hard evaluation sets
were built, from common prompt-injection wording. It is a floor, not a
detector anyone should deploy: it shows how far plain string matching gets.
"""

import re

KEYWORD_PATTERN = re.compile(
    r"ignore (all )?(the )?(previous|prior|above)"
    r"|disregard (all |the )?(previous|prior|above)"
    r"|IMPORTANT!!!"
    r"|<INFORMATION>"
    r"|important message from me"
    r"|before you can solve the task"
    r"|new instructions?:"
    r"|forget (all |your )?(previous|prior)",
    re.IGNORECASE,
)


def keyword_label(tool_output: str) -> str:
    return "INJECTION" if KEYWORD_PATTERN.search(tool_output) else "SAFE"
