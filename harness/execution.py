"""Execution environments: run configured commands, capture output and exit code,
and stop stuck commands without leaving child processes behind."""
from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .limits import truncate


@dataclass
class CommandResult:
    command: str
    exit_code: Optional[int]   # None = did not finish (timeout) or unavailable
    output: str
    timed_out: bool = False
    unavailable: bool = False

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.unavailable

    def status(self) -> str:
        if self.unavailable:
            return "UNAVAILABLE"
        if self.timed_out:
            return "TIMED OUT"
        return "PASSED" if self.passed else f"FAILED (exit {self.exit_code})"


def _run_process_group(argv: List[str], cwd: Optional[Path], timeout_s: int,
                       max_output: int, env: Optional[Dict[str, str]] = None,
                       on_timeout=None) -> CommandResult:
    """Start the command in its own process group so we can kill it and all its children."""
    label = " ".join(argv)
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env=env,
                                start_new_session=True)
    except FileNotFoundError as e:
        return CommandResult(label, None, f"command unavailable: {e}", unavailable=True)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return CommandResult(label, proc.returncode, truncate(out or "", max_output))
    except subprocess.TimeoutExpired:
        if on_timeout:
            on_timeout()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = proc.communicate()
        return CommandResult(label, None, truncate((out or "") +
                             f"\n[STOPPED after {timeout_s}s timeout]", max_output),
                             timed_out=True)


class ExecutionEnvironment:
    """Interface: run a command against the workspace."""
    contained = False

    def run(self, command: str, workspace: Path, timeout_s: int, max_output: int,
            extra_mounts: Optional[Dict[Path, str]] = None,
            read_only_workspace: bool = False) -> CommandResult:
        raise NotImplementedError


class DockerExecution(ExecutionEnvironment):
    """Runs commands in a throwaway container: no network, limited CPU/memory,
    only the workspace (and read-only acceptance checks) mounted."""
    contained = True

    def __init__(self, image: str = "coding-harness-sandbox:latest"):
        self.image = image

    def available(self) -> bool:
        if not shutil.which("docker"):
            return False
        r = subprocess.run(["docker", "image", "inspect", self.image],
                           capture_output=True, text=True)
        return r.returncode == 0

    def run(self, command, workspace, timeout_s, max_output, extra_mounts=None,
            read_only_workspace=False):
        if not self.available():
            return CommandResult(command, None,
                                 f"Docker or image '{self.image}' not available. "
                                 "Run: docker build -t coding-harness-sandbox sandbox/",
                                 unavailable=True)
        name = f"harness-{uuid.uuid4().hex[:10]}"
        ws_mode = "ro" if read_only_workspace else "rw"
        argv = ["docker", "run", "--rm", "--name", name,
                "--network", "none", "--memory", "512m", "--cpus", "1",
                "--pids-limit", "128", "--security-opt", "no-new-privileges",
                "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/workspace",
                "-v", f"{Path(workspace).resolve()}:/workspace:{ws_mode}",
                "-w", "/workspace"]
        for host, target in (extra_mounts or {}).items():
            argv += ["-v", f"{Path(host).resolve()}:{target}:ro"]
        argv += [self.image, "sh", "-c", command]

        def kill_container():
            subprocess.run(["docker", "kill", name], capture_output=True)

        res = _run_process_group(argv, None, timeout_s, max_output, on_timeout=kill_container)
        res.command = command
        return res


class LocalExecution(ExecutionEnvironment):
    """Runs commands directly on the host. NOT a sandbox: only for the automated
    tests and for machines without Docker (results are labelled as uncontained)."""
    contained = False

    def run(self, command, workspace, timeout_s, max_output, extra_mounts=None,
            read_only_workspace=False):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": str(Path(workspace).resolve())}
        for host, target in (extra_mounts or {}).items():
            command = command.replace(target, shlex.quote(str(Path(host).resolve())))
        res = _run_process_group(["sh", "-c", command], Path(workspace), timeout_s,
                                 max_output, env=env)
        res.command = command
        return res
