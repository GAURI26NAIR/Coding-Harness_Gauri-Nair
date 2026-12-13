from harness.limits import Limits, truncate
from harness.execution import LocalExecution
from conftest import act
from test_controller import make


def test_repeating_reply_hits_action_limit(repo, task):
    ctl, model = make(repo, task, [act("read_file", path="calc.py")], Limits(max_actions=4),
                      repeat=True)
    res = ctl.run_task()
    assert res.status == "stopped" and "action limit" in res.reason
    assert res.counters.actions == 4 and len(res.steps) == 4
    assert len(model.calls) == 4   # no fifth action was even requested


def test_repeated_denied_actions_stop_the_run(repo, task):
    ctl, _ = make(repo, task, [act("read_file", path="../../etc/passwd")],
                  Limits(max_denied=2), repeat=True)
    res = ctl.run_task()
    assert "denied-action limit" in res.reason and res.counters.denied == 3


def test_large_output_is_bounded_and_marked(repo):
    out = truncate("x" * 10000, 500)
    assert len(out) < 600 and "OUTPUT SHORTENED" in out
    r = LocalExecution().run("python -c \"print('y'*20000)\"", repo, 10, 1000)
    assert len(r.output) < 1100 and "OUTPUT SHORTENED" in r.output


def test_large_tool_result_to_model_is_bounded(repo, task):
    (repo / "big.txt").write_text("z" * 50000)
    ctl, model = make(repo, task, [act("read_file", path="big.txt"), act("finish", summary="")],
                      Limits(max_output_chars=1000))
    ctl.run_task()
    sent = model.calls[1][-1]["content"]
    assert len(sent) < 1300 and "SHORTENED" in sent


def test_failed_edits_are_counted_but_not_as_denied(repo, task):
    ctl, _ = make(repo, task, [act("edit_file", path="calc.py", old="nope", new="x"),
                               act("finish", summary="")])
    res = ctl.run_task()
    assert res.counters.tool_errors == 1 and res.counters.denied == 0


def test_identical_failing_action_stops_as_stuck(repo, task):
    bad = act("edit_file", path="calc.py", old="nope", new="x")
    ctl, model = make(repo, task, [bad, act("read_file", path="calc.py")] * 10, Limits(max_repeated_failures=3))
    res = ctl.run_task()
    assert "stuck" in res.reason and res.counters.tool_errors == 3
