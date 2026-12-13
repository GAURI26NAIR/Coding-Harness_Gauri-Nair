from harness.execution import LocalExecution
from harness.verification import VerificationReport
from conftest import act
from test_controller import make


def test_nonzero_exit_stays_visible(repo, task):
    r = LocalExecution().run("echo boom; exit 3", repo, 10, 1000)
    assert r.exit_code == 3 and "boom" in r.output
    assert not r.passed and r.status() == "FAILED (exit 3)"


def test_model_saying_done_does_not_make_checks_pass(repo, task):
    ctl, _ = make(repo, task, [act("run_check", name="fails"),
                               act("finish", summary="All checks passed!")])
    res = ctl.run_task()
    assert "exit_code=3" in res.steps[0].result
    r = LocalExecution().run(task.checks["fails"], repo, 10, 1000)
    report = VerificationReport(checks=[("fails", r)])
    assert report.all_passed is False


def test_unavailable_check_is_not_passed():
    from harness.execution import CommandResult
    r = CommandResult("x", None, "docker missing", unavailable=True)
    assert not r.passed and r.status() == "UNAVAILABLE"
    assert VerificationReport().all_passed is False  # no checks != passed


def test_stuck_command_is_stopped_with_children(repo):
    import time
    start = time.time()
    r = LocalExecution().run("sleep 30 & sleep 30; echo never", repo, 1, 1000)
    assert r.timed_out and time.time() - start < 10
    assert "never" not in r.output
