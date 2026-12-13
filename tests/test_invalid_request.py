from harness.limits import Limits
from conftest import act
from test_controller import make


def test_unknown_tool_is_denied_and_nothing_runs(repo, task):
    ctl, model = make(repo, task, [act("delete_everything", path="."), act("finish", summary="x")])
    res = ctl.run_task()
    assert res.counters.denied == 1 and res.counters.actions == 0
    assert "unknown tool" in model.calls[1][-1]["content"]
    assert (repo / "calc.py").exists()


def test_invalid_arguments_are_denied(repo, task):
    before = (repo / "calc.py").read_text()
    ctl, model = make(repo, task, [
        act("edit_file", path="calc.py"),                       # missing args
        '{"tool": "edit_file", "args": {"path": "calc.py", "old": 1, "new": 2}}',  # wrong types
        act("read_file", path="calc.py", mode="rw"),            # unexpected arg
        act("run_check", name="rm -rf /"),                      # not a configured check
        act("finish", summary="x")])
    res = ctl.run_task()
    assert res.counters.denied == 4 and res.counters.actions == 0
    assert (repo / "calc.py").read_text() == before


def test_unreadable_reply_is_retried_then_stops(repo, task):
    ctl, _ = make(repo, task, ["not json"], Limits(max_retries=2), repeat=True)
    res = ctl.run_task()
    assert res.status == "stopped" and "retry limit" in res.reason
    assert res.counters.retries == 3
