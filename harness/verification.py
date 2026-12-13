"""Final checks. Our own code runs the checks; the model's claim of success is ignored."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from .execution import CommandResult, ExecutionEnvironment
from .limits import Limits
from .task import Task
from .workspace import changed_files, diff


@dataclass
class VerificationReport:
    checks: List = field(default_factory=list)   # (label, CommandResult)
    changed: List[str] = field(default_factory=list)
    diff: str = ""

    @property
    def all_passed(self) -> bool:
        return bool(self.checks) and all(r.passed for _, r in self.checks)


class Verification:
    def __init__(self, task: Task, executor: ExecutionEnvironment, limits: Limits):
        self.task, self.executor, self.limits = task, executor, limits

    def run_acceptance(self, ws: Path) -> CommandResult:
        if not self.task.acceptance_command:
            return CommandResult("acceptance", None, "no acceptance check configured",
                                 unavailable=True)
        return self.executor.run(self.task.acceptance_command, ws,
                                 self.limits.command_timeout_s, self.limits.max_output_chars,
                                 extra_mounts={self.task.acceptance_path: "/acceptance"},
                                 read_only_workspace=True)

    def run_all(self, ws: Path) -> VerificationReport:
        rep = VerificationReport()
        rep.checks.append(("acceptance", self.run_acceptance(ws)))
        mounts = {self.task.acceptance_path: "/acceptance"} if self.task.acceptance_dir else None
        for name, cmd in self.task.checks.items():
            rep.checks.append((name, self.executor.run(
                cmd, ws, self.limits.command_timeout_s, self.limits.max_output_chars,
                extra_mounts=mounts, read_only_workspace=True)))
        rep.changed = changed_files(ws)
        rep.diff = diff(ws)
        return rep
