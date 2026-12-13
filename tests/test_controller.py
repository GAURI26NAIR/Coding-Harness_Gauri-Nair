from harness.controller import AgentController
from harness.execution import LocalExecution
from harness.limits import Limits
from harness.model_client import ScriptedModelClient
from harness.tools import RepositoryTools
from conftest import act


def make(repo, task, replies, limits=None, repeat=False):
    model = ScriptedModelClient(replies, repeat_last=repeat)
    ctl = AgentController(model, RepositoryTools(repo, task.allowed_edits), LocalExecution(),
                          task, repo, limits or Limits())
    return ctl, model


def test_scripted_reply_calls_correct_tool_and_gets_result(repo, task):
    ctl, model = make(repo, task, [act("read_file", path="calc.py"), act("finish", summary="done")])
    res = ctl.run_task()
    assert res.status == "finished"
    assert res.steps[0].tool == "read_file" and "return a - b" in res.steps[0].result
    # the tool result was sent back to the model on the next turn
    assert "return a - b" in model.calls[1][-1]["content"]


def test_full_scripted_fix(repo, task):
    ctl, _ = make(repo, task, [act("edit_file", path="calc.py", old="a - b", new="a + b"),
                               act("run_check", name="tests"), act("finish", summary="fixed")])
    res = ctl.run_task()
    assert res.status == "finished"
    assert "status=PASSED" in res.steps[1].result
