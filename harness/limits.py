"""Run limits and counters. The controller stops safely when a limit is reached."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Limits:
    max_actions: int = 30          # tool calls the model may make in one run
    max_denied: int = 5            # rejected tool calls before we give up
    max_retries: int = 3           # unusable model replies (e.g. bad JSON) in a row
    max_fix_rounds: int = 3         # edit-test-fix rounds after the model says 'finish'
    max_repeated_failures: int = 3  # identical failing action -> stop (stuck)
    max_output_chars: int = 4000   # tool output returned to the model / shown to user
    command_timeout_s: int = 60    # wall-clock limit for one command


@dataclass
class Counters:
    actions: int = 0
    denied: int = 0
    retries: int = 0
    tool_errors: int = 0
    errors: list = field(default_factory=list)


def truncate(text: str, limit: int) -> str:
    """Bound output and mark it clearly when it was shortened."""
    if len(text) <= limit:
        return text
    head = text[: limit // 2]
    tail = text[-limit // 2:]
    cut = len(text) - len(head) - len(tail)
    return f"{head}\n...[OUTPUT SHORTENED: {cut} characters removed]...\n{tail}"
