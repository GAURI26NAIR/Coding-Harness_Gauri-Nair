"""Command-line interface. Only parsing and printing live here; the logic is in app.py.

  python -m harness projects                      allowed projects and their tasks
  python -m harness start tasks/<task>.json       start a task as a saved session
  python -m harness sessions                      list saved sessions
  python -m harness show <id> [--history]         inspect a session
  python -m harness cancel <id>                   cancel a running session (other terminal)
  python -m harness resume <id> [--accept]        resume safely from the last checkpoint
  python -m harness tasks/<task>.json             (Stage 1 style, same as start)
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

from .app import HarnessApp, HarnessError
from .model_client import OllamaClient

ROOT = Path(__file__).resolve().parent.parent


def load_settings(path: Path) -> dict:
    settings = json.loads((ROOT / "settings.example.json").read_text())
    if path.exists():
        user = json.loads(path.read_text())
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(settings.get(k), dict):
                settings[k].update(v)
            else:
                settings[k] = v
    return settings


def print_final(session) -> int:
    rep = session.final_report
    c = session.counters
    print(f"\nRun {session.status}: {session.reason}")
    print(f"Actions {c.get('actions')}, denied {c.get('denied')}, failed tool calls "
          f"{c.get('tool_errors')}, retries {c.get('retries')}, fix rounds {session.fix_rounds}")
    if session.summary:
        print(f"Model summary (not trusted, see checks below): {session.summary}")
    if not rep:
        return 1
    print(f"\nChanged files: {', '.join(rep['changed']) or '(none)'}")
    print("\n=== DIFF ===\n" + (rep["diff"] or "(no changes)"))
    print("=== FINAL CHECKS (run by the harness, not the model) ===")
    for ch in rep["checks"]:
        print(f"  {ch['name']:<14} {ch['status']}")
    for ch in rep["checks"]:
        if not ch["passed"]:
            print(f"\n--- output of {ch['name']} ---\n{ch['output']}")
    if rep["unfinished"]:
        print("\nUNFINISHED WORK:\n  - " + "\n  - ".join(rep["unfinished"]))
    print("\nOVERALL:", "SUCCESS" if rep["all_passed"] and session.status == "finished"
          else "NOT VERIFIED - see failed/unavailable checks and unfinished work")
    print(f"Session saved: {session.id}")
    return 0 if rep["all_passed"] and session.status == "finished" else 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0].endswith(".json"):          # Stage 1 style call
        argv = ["start"] + argv
    p = argparse.ArgumentParser(prog="harness", description="Small coding harness")
    p.add_argument("--settings", default=str(ROOT / "settings.json"))
    sub = p.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("start", help="start a task")
    st.add_argument("task")
    rs = sub.add_parser("resume", help="resume a saved session")
    rs.add_argument("id")
    rs.add_argument("--accept", action="store_true",
                    help="accept uncertain/mismatched state after inspecting it (never replays)")
    for sp in (st, rs):
        sp.add_argument("--model", help="override the Ollama model name")
        sp.add_argument("--max-actions", type=int)
        sp.add_argument("--local", action="store_true",
                        help="run commands on the host instead of Docker (NOT contained)")
    sub.add_parser("projects", help="list allowed projects and tasks")
    sub.add_parser("sessions", help="list saved sessions")
    sh = sub.add_parser("show", help="show a saved session")
    sh.add_argument("id")
    sh.add_argument("--history", action="store_true")
    cn = sub.add_parser("cancel", help="cancel a running session")
    cn.add_argument("id")
    a = p.parse_args(argv)

    s = load_settings(Path(a.settings))
    if getattr(a, "max_actions", None):
        s["limits"]["max_actions"] = a.max_actions
    model = None
    if getattr(a, "model", None):
        model = OllamaClient(a.model, s["ollama_host"])
    app = HarnessApp(ROOT, s, local=getattr(a, "local", False), model=model, emit=print)

    try:
        if a.cmd == "projects":
            for name, proj in app.projects().items():
                print(f"{name}: {proj['repo_url']}\n  {proj.get('description', '')}")
                for t in app.tasks_for(name):
                    src = Path(t.source)
                    shown = src.relative_to(ROOT) if ROOT in src.parents else src
                    print(f"  - {shown}  ({t.name})")
            return 0
        if a.cmd == "sessions":
            for se in app.store.list():
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(se.updated))
                print(f"{se.id:<45} {se.status:<10} actions {se.counters.get('actions', 0):<3} "
                      f"{when}  {se.reason[:60]}")
            return 0
        if a.cmd == "show":
            se = app.store.load(a.id)
            print(f"Session {se.id}\nTask: {se.task_name}\nStatus: {se.status} ({se.reason})")
            print(f"Request: {se.request}\nStart commit: {se.start_commit}\nWorkspace: {se.workspace}")
            print(f"Allowed edits: {', '.join(se.allowed_edits)}\nChecks: {', '.join(se.checks)}")
            print(f"Counters: {se.counters}  fix rounds: {se.fix_rounds}")
            if se.pending_action:
                print(f"PENDING (uncertain) action: {se.pending_action}")
            for ua in se.uncertain_actions:
                print(f"Uncertain action (not replayed): {ua}")
            print("\nSteps:")
            for st_ in se.steps:
                print(f"  [{st_['n']}] {st_['tool']} {'ok' if st_['ok'] else 'ERROR'}")
            if se.errors:
                print("\nErrors:\n  - " + "\n  - ".join(e[:150] for e in se.errors[-10:]))
            if se.check_results:
                print("\nLast checks in the fix loop:")
                for ch in se.check_results:
                    print(f"  {ch['name']:<14} {ch['status']}")
            if se.final_report:
                print_final(se)
            if a.history:
                print("\n=== HISTORY ===")
                for h in se.history:
                    print(f"--- {h['role']} ---\n{h['content'][:1500]}")
            return 0
        if a.cmd == "cancel":
            app.request_cancel(a.id)
            print(f"Cancel requested for {a.id}. The run stops within a second.")
            return 0

        def on_sigint(signum, frame):            # Ctrl+C -> clean cancel
            if app.active_cancel:
                print("\nCancelling... (stopping model request/command, saving session)")
                app.active_cancel.cancel()
            else:
                raise KeyboardInterrupt
        signal.signal(signal.SIGINT, on_sigint)

        if a.cmd == "start":
            if app.executor.contained is False:
                print("WARNING: --local runs repository code on your machine without a sandbox.")
            session = app.start(a.task)
        else:
            session = app.resume(a.id, accept=a.accept)
            if session.status == "paused":
                print(f"\nPAUSED: {session.reason}")
                return 2
        return print_final(session)
    except (HarnessError, FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
