from harness.limits import Limits
from conftest import act
from test_stage2_sessions import ctl

WRONG = act("edit_file", path="inventory.py", old="        self.qty -= n\n",
            new="        self.qty -= n\n\n    def release(self, n):\n        self.qty -= n\n")
TEST = ("\n\ndef test_release():\n    from inventory import Stock\n    s = Stock(5)\n"
        "    s.release(2)\n    assert s.qty == 7\n")


def add_feature_test(ws):
    (ws / "test_orders.py").write_text((ws / "test_orders.py").read_text() + TEST)


def test_failed_check_guides_the_fix(gitrepo, gittask):
    add_feature_test(gitrepo)
    replies = [WRONG, act("finish", summary="done"),
               act("edit_file", path="inventory.py", old="    def release(self, n):\n        self.qty -= n\n",
                   new="    def release(self, n):\n        self.qty += n\n"),
               act("finish", summary="fixed")]
    c = ctl(gitrepo, gittask, replies)
    res = c.run_task()
    assert res.status == "finished" and c.session.fix_rounds == 1
    # the failing test output was sent back to the model before its fix
    feedback = c.model.calls[2][-1]["content"]
    assert "CHECKS FAILED" in feedback and "assert 3 == 7" in feedback
    assert c.session.check_results[0]["passed"]


def test_fix_rounds_are_bounded_and_failures_never_pass(gitrepo, gittask):
    add_feature_test(gitrepo)
    replies = [WRONG] + [act("finish", summary="I am sure it works")] * 10
    c = ctl(gitrepo, gittask, replies, limits=Limits(max_fix_rounds=2))
    res = c.run_task()
    assert res.status == "stopped" and "after 2 fix rounds" in res.reason
    assert c.session.fix_rounds == 3
    assert not c.session.check_results[0]["passed"]
    assert c.session.check_results[0]["status"].startswith("FAILED")
