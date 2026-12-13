"""Saved sessions, checkpoints and safe resume.

A session is one JSON file: sessions/<id>/session.json. It is rewritten atomically
(write to a temp file, then rename) after every step, so a crash leaves either the
old or the new version, never a half-written file.

Checkpoint design
-----------------
* Before a *mutating* action (edit_file, write_file, run_check) the action is saved
  as `pending_action`. After it finishes, the result is recorded, the checkpoint is
  updated, and `pending_action` is cleared.
* The checkpoint stores the SHA-256 of every file that differs from the start
  commit (i.e. the harness's own edits) plus HEAD.
* On resume we re-check: workspace exists, HEAD is still the start commit, the file
  hashes match the checkpoint, the task's scope (allowed edits, checks) is
  unchanged, every changed file is still allowed, and limits are not used up.
* A leftover `pending_action` means the run was interrupted in the middle of a
  mutating action: its effect is UNCERTAIN. We pause and never replay it
  automatically. The user can inspect the workspace and resume with --accept,
  which records the action as "uncertain, not replayed" and re-checkpoints.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

MUTATING_TOOLS = {"edit_file", "write_file", "run_check"}


@dataclass
class Session:
    id: str
    task_file: str
    task_name: str
    request: str
    start_commit: str
    allowed_edits: List[str]
    checks: Dict[str, str]
    loop_checks: List[str]
    workspace: str
    status: str = "created"     # created|running|finished|stopped|cancelled|paused|failed
    reason: str = ""
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    counters: Dict = field(default_factory=lambda: {"actions": 0, "denied": 0, "retries": 0,
                                                     "tool_errors": 0})
    fix_rounds: int = 0
    history: List[Dict] = field(default_factory=list)       # messages for the model
    steps: List[Dict] = field(default_factory=list)          # tool calls and results
    errors: List[str] = field(default_factory=list)
    check_results: List[Dict] = field(default_factory=list)  # latest checks run by harness
    checkpoint: Dict = field(default_factory=dict)           # {"head":..., "files": {path: sha}}
    pending_action: Optional[Dict] = None
    uncertain_actions: List[Dict] = field(default_factory=list)
    summary: str = ""
    final_report: Dict = field(default_factory=dict)        # verification after the run


def _git(ws: Path, *args) -> str:
    r = subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True)
    return r.stdout


def file_hashes(ws: Path) -> Dict[str, str]:
    """SHA-256 of every file that differs from HEAD (modified or new)."""
    out = {}
    for line in _git(ws, "status", "--porcelain", "--untracked-files=all").splitlines():
        rel = line[3:].strip().strip('"')
        p = ws / rel
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "DELETED"
    return out


def make_checkpoint(ws: Path) -> Dict:
    return {"head": _git(ws, "rev-parse", "HEAD").strip(), "files": file_hashes(ws),
            "time": time.time()}


class SessionStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def new_id(self, task_name: str) -> str:
        return f"{time.strftime('%Y%m%d-%H%M%S')}-{task_name}-{uuid.uuid4().hex[:4]}"

    def path(self, sid: str) -> Path:
        if "/" in sid or ".." in sid:
            raise ValueError("invalid session id")
        return self.root / sid / "session.json"

    def cancel_flag(self, sid: str) -> Path:
        return self.root / sid / "CANCEL"

    def save(self, s: Session) -> None:
        s.updated = time.time()
        p = self.path(s.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(s), indent=2))
        os.replace(tmp, p)                   # atomic on the same file system

    def load(self, sid: str) -> Session:
        p = self.path(sid)
        if not p.exists():
            raise FileNotFoundError(f"no session '{sid}'")
        return Session(**json.loads(p.read_text()))

    def list(self) -> List[Session]:
        out = []
        for d in sorted(self.root.iterdir()):
            if (d / "session.json").exists():
                try:
                    out.append(self.load(d.name))
                except Exception:
                    pass
        return out


ACCEPTABLE = ("uncertain", "mismatch")   # the user may accept these after inspecting


def resume_problems(s: Session, task_allowed: List[str], task_checks: Dict[str, str],
                    max_actions: int) -> List[Dict[str, str]]:
    """Everything that must be true before a session may continue.
    Returns problems as {"kind", "msg"}; empty means it is safe to resume.
    kinds: uncertain / mismatch (acceptable with --accept), blocking (never)."""
    problems: List[Dict[str, str]] = []

    def add(kind, msg):
        problems.append({"kind": kind, "msg": msg})

    ws = Path(s.workspace)
    if not (ws / ".git").exists():
        add("blocking", f"workspace missing: {ws}")
        return problems
    if s.pending_action:
        a = s.pending_action
        add("uncertain", f"UNCERTAIN: the run was interrupted during {a['tool']} "
                        f"{json.dumps(a['args'])[:120]} (step {a['step']}). Its effect is "
                        "unknown; it will NOT be replayed. Inspect the workspace, then "
                        "resume with --accept.")
    head = _git(ws, "rev-parse", "HEAD").strip()
    if head != s.start_commit:
        add("blocking", f"HEAD moved: expected {s.start_commit[:10]}, found {head[:10]}")
    saved = s.checkpoint.get("files", {})
    now = file_hashes(ws)
    for rel in sorted(set(saved) | set(now)):
        if saved.get(rel) != now.get(rel):
            add("mismatch", f"working copy differs from checkpoint: {rel}")
    if sorted(task_allowed) != sorted(s.allowed_edits) or task_checks != s.checks:
        add("blocking", "task scope changed since the session started (allowed edits or checks)")
    for rel in now:
        if not any(fnmatch.fnmatch(rel, pat) for pat in task_allowed):
            add("blocking", f"changed file is not allowed by the task: {rel}")
    if s.counters.get("actions", 0) >= max_actions:
        add("blocking", f"action limit already used up ({s.counters['actions']}/{max_actions})")
    return problems
