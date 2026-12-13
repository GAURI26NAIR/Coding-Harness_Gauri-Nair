"""Creates a disposable copy of the target repository at the exact starting commit."""
from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path

from .task import Task


def _git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def prepare_workspace(task: Task, root: Path) -> Path:
    root = Path(root)
    cache = root / ".cache" / task.name
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", task.repo_url, str(cache))
    ws = root / "workspaces" / f"{task.name}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    ws.parent.mkdir(parents=True, exist_ok=True)
    _git("clone", "--quiet", "--no-hardlinks", str(cache), str(ws))
    _git("checkout", "--quiet", task.commit, cwd=ws)
    _git("remote", "remove", "origin", cwd=ws)          # no push possible
    _git("config", "core.hooksPath", "/dev/null", cwd=ws)  # no repo hooks run
    return ws


def changed_files(ws: Path) -> list:
    out = _git("status", "--porcelain", "--untracked-files=all", cwd=ws)
    return [line[3:] for line in out.splitlines() if line.strip()]


def diff(ws: Path) -> str:
    _git("add", "--intent-to-add", "--all", cwd=ws)  # include new files in the diff
    return _git("diff", cwd=ws)
