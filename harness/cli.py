"""Command-line interface. Kept separate from the core logic in controller.py."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .controller import AgentController
from .execution import DockerExecution, LocalExecution
from .limits import Limits
from .model_client import OllamaClient
from .task import Task
from .tools import RepositoryTools
from .verification import Verification
from .workspace import prepare_workspace

ROOT = Path(__file__).resolve().parent.parent


def load_settings(path: Path) -> dict:
    example = ROOT / "settings.example.json"
    settings = json.loads(example.read_text())
    if path.exists():
        settings.update(json.loads(path.read_text()))
    return settings


def print_report(title, report):
    print(f"\n=== {title} ===")
    for label, r in report.checks:
        print(f"  {label:<12} {r.status()}")
    if not report.all_passed:
        for label, r in report.checks:
            if not r.passed:
                print(f"\n--- output of {label} ---\n{r.output}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="harness", description="Small coding harness")
    p.add_argument("task", help="path to a task JSON file, e.g. tasks/fix_negative_qty.json")
    p.add_argument("--settings", default=str(ROOT / "settings.json"))
    p.add_argument("--model", help="override the Ollama model name")
    p.add_argument("--max-actions", type=int)
    p.add_argument("--local", action="store_true",
                   help="run commands on the host instead of Docker (NOT contained)")
    a = p.parse_args(argv)

    s = load_settings(Path(a.settings))
    limits = Limits(**s.get("limits", {}))
    if a.max_actions:
        limits.max_actions = a.max_actions
    task = Task.load(a.task)
    executor = LocalExecution() if a.local else DockerExecution(s["sandbox_image"])
    if not executor.contained:
        print("WARNING: --local runs repository code on your machine without a sandbox.")

    print(f"Task: {task.name}\nRequest: {task.request}\n")
    ws = prepare_workspace(task, ROOT)
    print(f"Workspace (disposable copy): {ws}  @ {task.commit[:10]}")

    verifier = Verification(task, executor, limits)
    before = verifier.run_acceptance(ws)
    print(f"Acceptance check on starting code: {before.status()}  (expected: FAILED)\n")

    model = OllamaClient(a.model or s["model"], s["ollama_host"])
    tools = RepositoryTools(ws, task.allowed_edits)
    ctl = AgentController(model, tools, executor, task, ws, limits, on_event=print)
    result = ctl.run_task()

    c = result.counters
    print(f"\nRun {result.status}: {result.reason}")
    print(f"Actions {c.actions}/{limits.max_actions}, denied {c.denied}, "
          f"failed tool calls {c.tool_errors}, retries {c.retries}")
    if result.summary:
        print(f"Model summary (not trusted, see checks below): {result.summary}")

    report = verifier.run_all(ws)
    print(f"\nChanged files: {', '.join(report.changed) or '(none)'}")
    print("\n=== DIFF ===\n" + (report.diff or "(no changes)"))
    print_report("FINAL CHECKS (run by the harness, not the model)", report)
    print("\nOVERALL:", "SUCCESS" if report.all_passed else "NOT VERIFIED - see failed/unavailable checks")
    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
