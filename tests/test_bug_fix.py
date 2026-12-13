"""Bug-fix acceptance on the real target repository (Cosmic Python) with a scripted
model. Needs network the first time to clone the target; skipped if that fails."""
from pathlib import Path

import pytest

from harness.controller import AgentController
from harness.execution import LocalExecution
from harness.limits import Limits
from harness.model_client import ScriptedModelClient
from harness.task import Task
from harness.tools import RepositoryTools
from harness.verification import Verification
from harness.workspace import prepare_workspace
from conftest import act

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def target(tmp_path_factory):
    task = Task.load(ROOT / "tasks" / "fix_negative_qty.json")
    try:
        ws = prepare_workspace(task, tmp_path_factory.mktemp("h"))
    except Exception as e:  # offline
        pytest.skip(f"cannot clone target repository: {e}")
    return task, ws


def test_acceptance_fails_before_and_passes_after(target):
    task, ws = target
    ex = LocalExecution()
    ver = Verification(task, ex, Limits())
    assert not ver.run_acceptance(ws).passed           # bug reproduced

    replies = [
        act("read_file", path="model.py"),
        act("edit_file", path="model.py", old="class OutOfStock(Exception):\n    pass\n",
            new="class OutOfStock(Exception):\n    pass\n\n\nclass InvalidQuantity(Exception):\n    pass\n"),
        act("edit_file", path="model.py",
            old="def allocate(line: OrderLine, batches: List[Batch]) -> str:\n",
            new="def allocate(line: OrderLine, batches: List[Batch]) -> str:\n"
                "    if line.qty <= 0:\n"
                "        raise InvalidQuantity(f\"Invalid quantity {line.qty}\")\n"),
        act("run_check", name="unit_tests"),
        act("finish", summary="reject non-positive quantities"),
    ]
    ctl = AgentController(ScriptedModelClient(replies), RepositoryTools(ws, task.allowed_edits),
                          ex, task, ws, Limits())
    res = ctl.run_task()
    assert res.status == "finished"

    report = ver.run_all(ws)
    assert report.all_passed, [(n, r.output) for n, r in report.checks]   # acceptance + existing tests
    assert report.changed == ["model.py"]
