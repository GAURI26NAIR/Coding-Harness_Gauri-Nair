import threading
import time

from harness.cancel import CancelToken
from harness.controller import AgentController, new_session
from harness.execution import LocalExecution
from harness.limits import Limits
from harness.model_client import ModelClient, ScriptedModelClient
from harness.navigation import Navigator
from harness.session import SessionStore, resume_problems
from harness.tools import RepositoryTools
from conftest import act

FIX = [act("read_file", path="inventory.py"),
       act("edit_file", path="inventory.py", old="        self.qty -= n\n",
           new="        self.qty -= n\n\n    def release(self, n):\n        self.qty += n\n")]


def ctl(ws, task, replies, store=None, session=None, limits=None, cancel=None, model=None):
    tools = RepositoryTools(ws, task.allowed_edits)
    s = session or new_session(task, ws, "s1")
    return AgentController(model or ScriptedModelClient(replies), tools, LocalExecution(), task, ws,
                           limits or Limits(), navigator=Navigator(tools, task.commit),
                           session=s, store=store, cancel=cancel)


def test_session_reopens_after_restart(gitrepo, gittask, tmp_path):
    store = SessionStore(tmp_path / "sessions")
    replies = FIX + [act("unknown_tool"), act("finish", summary="added release")]
    ctl(gitrepo, gittask, replies, store=store).run_task()
    again = SessionStore(tmp_path / "sessions").load("s1")      # a fresh "process"
    assert again.request == gittask.request and again.start_commit == gittask.commit
    assert again.allowed_edits == ["inventory.py", "orders.py"]
    assert [s["tool"] for s in again.steps] == ["read_file", "edit_file"]
    assert any("unknown tool" in e for e in again.errors)
    assert again.check_results[0]["name"] == "tests" and again.check_results[0]["passed"]
    assert again.status == "finished" and len(again.history) > 4
    assert "inventory.py" in again.checkpoint["files"]


def test_cancel_during_command_stops_and_cleans_up(gitrepo, gittask, tmp_path):
    store = SessionStore(tmp_path / "sessions")
    token = CancelToken()
    model = ScriptedModelClient([act("run_check", name="slow"), act("read_file", path="orders.py")])
    c = ctl(gitrepo, gittask, None, store=store, cancel=token, model=model)
    threading.Timer(1.0, token.cancel).start()
    start = time.time()
    res = c.run_task()
    assert res.status == "cancelled" and time.time() - start < 10
    assert len(model.calls) == 1                     # no further model requests/actions
    time.sleep(1.5)
    assert not (gitrepo / "LATE_WRITE").exists()     # child processes were killed
    saved = store.load("s1")
    assert saved.status == "cancelled" and saved.pending_action["tool"] == "run_check"


class SlowModel(ModelClient):
    def request_action(self, messages):
        time.sleep(30)
        return act("finish", summary="")


def test_cancel_during_model_request(gitrepo, gittask):
    token = CancelToken()
    c = ctl(gitrepo, gittask, None, cancel=token, model=SlowModel())
    threading.Timer(0.5, token.cancel).start()
    start = time.time()
    res = c.run_task()
    assert res.status == "cancelled" and "model request" in res.reason
    assert time.time() - start < 5
    assert c.session.pending_action is None          # nothing was half-done


def test_cancel_flag_file_from_another_process(gitrepo, gittask, tmp_path):
    flag = tmp_path / "CANCEL"
    token = CancelToken(flag)
    c = ctl(gitrepo, gittask, None, cancel=token, model=SlowModel())
    threading.Timer(0.5, flag.write_text, args=("x",)).start()
    assert c.run_task().status == "cancelled"


def _interrupted_session(gitrepo, gittask, tmp_path):
    """Run two actions, then stop on the action limit -> a resumable session."""
    store = SessionStore(tmp_path / "sessions")
    ctl(gitrepo, gittask, FIX, store=store, limits=Limits(max_actions=2)).run_task()
    return store, store.load("s1")


def test_resume_continues_with_consumed_limits(gitrepo, gittask, tmp_path):
    store, s = _interrupted_session(gitrepo, gittask, tmp_path)
    assert s.counters["actions"] == 2
    assert resume_problems(s, gittask.allowed_edits, gittask.checks, 4) == []
    model = ScriptedModelClient([act("git_status"), act("read_file", path="orders.py"),
                                 act("read_file", path="orders.py")])
    res = ctl(gitrepo, gittask, None, store=store, session=s, limits=Limits(max_actions=4),
              model=model).run_task()
    assert "action limit reached (4)" in res.reason
    assert res.counters.actions == 4 and len(model.calls) == 2     # only 2 more were allowed
    assert "release" in (gitrepo / "inventory.py").read_text()     # earlier edit kept


def test_resume_pauses_when_working_copy_changed(gitrepo, gittask, tmp_path):
    _, s = _interrupted_session(gitrepo, gittask, tmp_path)
    (gitrepo / "inventory.py").write_text("tampered = True\n")
    probs = resume_problems(s, gittask.allowed_edits, gittask.checks, 30)
    assert [p["kind"] for p in probs] == ["mismatch"]


def test_resume_rechecks_permissions(gitrepo, gittask, tmp_path):
    _, s = _interrupted_session(gitrepo, gittask, tmp_path)
    probs = resume_problems(s, ["orders.py"], gittask.checks, 30)      # scope narrowed
    kinds = {p["kind"] for p in probs}
    assert kinds == {"blocking"}
    assert any("not allowed" in p["msg"] for p in probs)
    assert any("action limit" in p["msg"] for p in resume_problems(s, gittask.allowed_edits,
                                                                   gittask.checks, 2))


def test_uncertain_interrupted_action_is_never_replayed(gitrepo, gittask, tmp_path):
    store, s = _interrupted_session(gitrepo, gittask, tmp_path)
    s.pending_action = {"tool": "edit_file", "step": 3,
                        "args": {"path": "orders.py", "old": "x", "new": "y"}}
    store.save(s)
    probs = resume_problems(store.load("s1"), gittask.allowed_edits, gittask.checks, 30)
    assert probs[0]["kind"] == "uncertain" and "NOT be replayed" in probs[0]["msg"]
