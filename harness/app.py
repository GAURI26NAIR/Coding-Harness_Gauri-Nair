"""Core application logic used by the CLI (and usable by a UI): select an allowed
project, start a task as a saved session, list/show sessions, cancel, safe resume.
No printing of results here except through the `emit` callback."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Dict, Optional

from .cancel import CancelToken
from .context import ContextConfig, ContextManager
from .controller import AgentController, RunResult, new_session
from .execution import DockerExecution, LocalExecution
from .limits import Limits
from .model_client import ModelClient, OllamaClient
from .navigation import Navigator
from .session import ACCEPTABLE, Session, SessionStore, make_checkpoint, resume_problems
from .task import Task
from .tools import RepositoryTools
from .verification import Verification
from .workspace import prepare_workspace


class HarnessError(Exception):
    pass


class HarnessApp:
    def __init__(self, root: Path, settings: Dict, local: bool = False,
                 model: Optional[ModelClient] = None,
                 emit: Optional[Callable[[str], None]] = None):
        self.root = Path(root)
        self.settings = settings
        self.limits = Limits(**settings.get("limits", {}))
        self.context_cfg = ContextConfig(**settings.get("context", {}))
        self.executor = LocalExecution() if local else DockerExecution(settings["sandbox_image"])
        self.model = model or OllamaClient(settings["model"], settings["ollama_host"])
        self.emit = emit or (lambda m: None)
        self.store = SessionStore(self.root / "sessions")
        self.active_cancel: Optional[CancelToken] = None

    # ---- projects -------------------------------------------------------
    def projects(self) -> Dict:
        p = self.root / "projects.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def tasks_for(self, project: str):
        out = []
        for f in sorted((self.root / "tasks").glob("*.json")):
            t = Task.load(f)
            if t.project == project:
                out.append(t)
        return out

    def check_project(self, task: Task) -> None:
        projects = self.projects()
        proj = projects.get(task.project)
        if proj is None:
            raise HarnessError(f"project '{task.project}' is not in projects.json "
                               f"(allowed: {', '.join(projects) or 'none'})")
        if proj["repo_url"] != task.repo_url:
            raise HarnessError(f"task repo {task.repo_url} does not match allowed project "
                               f"'{task.project}' ({proj['repo_url']})")

    # ---- running ------------------------------------------------------------
    def _controller(self, task: Task, session: Session) -> AgentController:
        ws = Path(session.workspace)
        tools = RepositoryTools(ws, task.allowed_edits)
        nav = Navigator(tools, task.commit)
        self.active_cancel = CancelToken(self.store.cancel_flag(session.id))
        return AgentController(self.model, tools, self.executor, task, ws, self.limits,
                               on_event=self.emit, navigator=nav,
                               context=ContextManager(nav, self.context_cfg),
                               session=session, store=self.store, cancel=self.active_cancel)

    def _verify(self, task: Task, session: Session, result: RunResult):
        report = Verification(task, self.executor, self.limits).run_all(Path(session.workspace))
        unfinished = []
        if result.status != "finished":
            unfinished.append(f"run {result.status}: {result.reason}")
        unfinished += [f"check {n} {r.status()}" for n, r in report.checks if not r.passed]
        unfinished += [f"uncertain action: {a['tool']} (step {a['step']})"
                       for a in session.uncertain_actions]
        session.final_report = {
            "checks": [{"name": n, "status": r.status(), "passed": r.passed, "output": r.output}
                       for n, r in report.checks],
            "changed": report.changed, "diff": report.diff,
            "all_passed": report.all_passed, "unfinished": unfinished}
        self.store.save(session)
        return report

    def start(self, task_path) -> Session:
        task = Task.load(task_path)
        if task.project:
            self.check_project(task)
        ws = prepare_workspace(task, self.root)
        self.emit(f"Workspace (disposable copy): {ws}  @ {task.commit[:10]}")
        before = Verification(task, self.executor, self.limits).run_acceptance(ws)
        self.emit(f"Acceptance check on starting code: {before.status()}  (expected: FAILED)")
        session = new_session(task, ws, self.store.new_id(task.name))
        session.task_file = str(Path(task_path).resolve())
        session.checkpoint = make_checkpoint(ws)
        self.store.save(session)
        self.emit(f"Session: {session.id}   (cancel: Ctrl+C or `python -m harness cancel {session.id}`)\n")
        result = self._controller(task, session).run_task()
        self._verify(task, session, result)
        return session

    def resume(self, sid: str, accept: bool = False) -> Session:
        session = self.store.load(sid)
        if session.status == "finished":
            raise HarnessError("session already finished; nothing to resume")
        task = Task.load(session.task_file)
        problems = resume_problems(session, task.allowed_edits, task.checks,
                                   self.limits.max_actions)
        for p in problems:
            self.emit(f"  [{p['kind']}] {p['msg']}")
        blocking = [p for p in problems if p["kind"] not in ACCEPTABLE]
        if blocking or (problems and not accept):
            session.status = "paused"
            session.reason = "resume paused: " + "; ".join(p["msg"] for p in problems)
            self.store.save(session)
            if not blocking:
                self.emit("Resume paused. Inspect the workspace, then run again with --accept.")
            return session
        if session.pending_action:              # accepted: record, never replay
            a = dict(session.pending_action, resolution="interrupted; accepted by user; not replayed")
            session.uncertain_actions.append(a)
            session.history.append({"role": "user", "content":
                f"NOTE: your earlier action {a['tool']} was interrupted and was NOT replayed. "
                "Its effect is unknown: inspect the files before continuing."})
            session.pending_action = None
        session.checkpoint = make_checkpoint(Path(session.workspace))
        flag = self.store.cancel_flag(sid)
        if flag.exists():
            flag.unlink()
        self.emit(f"Resuming {sid}: actions used {session.counters.get('actions', 0)}/"
                  f"{self.limits.max_actions}, fix rounds {session.fix_rounds}/{self.limits.max_fix_rounds}\n")
        result = self._controller(task, session).run_task()
        self._verify(task, session, result)
        return session

    def request_cancel(self, sid: str) -> None:
        self.store.load(sid)                    # validates the id
        self.store.cancel_flag(sid).parent.mkdir(parents=True, exist_ok=True)
        self.store.cancel_flag(sid).write_text("cancel requested\n")
