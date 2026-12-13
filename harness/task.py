"""Task definition: what to change, where, and how success is checked."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List


@dataclass
class Task:
    name: str
    repo_url: str
    commit: str
    request: str
    allowed_edits: List[str]
    checks: Dict[str, str]                 # name -> command the model may run
    acceptance_dir: str = ""               # kept OUTSIDE the agent's workspace
    acceptance_command: str = ""
    base_dir: Path = field(default=Path("."))
    loop_checks: List[str] = field(default_factory=list)  # run by the harness on 'finish'
    project: str = ""
    source: str = ""

    @classmethod
    def load(cls, path) -> "Task":
        path = Path(path)
        data = json.loads(path.read_text())
        acc = data.get("acceptance", {})
        return cls(name=data["name"], repo_url=data["repo_url"], commit=data["commit"],
                   request=data["request"], allowed_edits=data["allowed_edits"],
                   checks=data["checks"], acceptance_dir=acc.get("dir", ""),
                   acceptance_command=acc.get("command", ""),
                   base_dir=path.resolve().parent.parent,
                   loop_checks=data.get("loop_checks", []),
                   project=data.get("project", ""), source=str(path))

    @property
    def acceptance_path(self) -> Path:
        return (self.base_dir / self.acceptance_dir).resolve()
