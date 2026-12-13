"""Stage 2 feature on the real target repository, through the application layer
(the same code the CLI uses), with a scripted model. Needs network once."""
import shutil
from pathlib import Path

import pytest

from harness.app import HarnessApp, HarnessError
from harness.cli import load_settings
from harness.model_client import ScriptedModelClient
from harness.task import Task
from harness.verification import Verification
from harness.execution import LocalExecution
from harness.limits import Limits
from harness.workspace import prepare_workspace
from conftest import act

ROOT = Path(__file__).resolve().parent.parent

REPLIES = [
    act("find_symbol", name="allocate"),
    act("read_file", path="model.py"),
    act("edit_file", path="model.py", old="class OutOfStock(Exception):\n    pass\n",
        new="class OutOfStock(Exception):\n    pass\n\n\nclass NotAllocated(Exception):\n    pass\n"),
    act("edit_file", path="model.py", old='        raise OutOfStock(f"Out of stock for sku {line.sku}")\n',
        new='        raise OutOfStock(f"Out of stock for sku {line.sku}")\n\n\n'
            'def deallocate(line: OrderLine, batches: List[Batch]) -> str:\n'
            '    for b in batches:\n'
            '        if line in b._allocations:\n'
            '            b.deallocate(line)\n'
            '            return b.reference\n'
            '    raise NotAllocated(f"Line {line.orderid} is not allocated")\n'),
    act("finish", summary="model part done"),          # services part missing -> checks fail
    act("read_file", path="services.py"),
    act("edit_file", path="services.py", old="    session.commit()\n    return batchref\n",
        new="    session.commit()\n    return batchref\n\n\n"
            "def deallocate(line: OrderLine, repo: AbstractRepository, session) -> str:\n"
            "    batches = repo.list()\n"
            "    if not is_valid_sku(line.sku, batches):\n"
            "        raise InvalidSku(f\"Invalid sku {line.sku}\")\n"
            "    batchref = model.deallocate(line, batches)\n"
            "    session.commit()\n"
            "    return batchref\n"),
    act("finish", summary="feature complete"),
]


@pytest.fixture(scope="module")
def app_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("approot")
    for name in ("tasks", "acceptance"):
        shutil.copytree(ROOT / name, root / name)
    shutil.copy(ROOT / "projects.json", root / "projects.json")
    task = Task.load(root / "tasks" / "add_deallocate.json")
    try:
        prepare_workspace(task, root)          # warms the clone cache
    except Exception as e:
        pytest.skip(f"cannot clone target repository: {e}")
    return root


def test_feature_check_fails_on_start_for_expected_reason(app_root):
    task = Task.load(app_root / "tasks" / "add_deallocate.json")
    ws = prepare_workspace(task, app_root)
    r = Verification(task, LocalExecution(), Limits()).run_acceptance(ws)
    assert not r.passed and "has no attribute 'deallocate'" in r.output


def test_feature_across_modules_with_fix_loop(app_root):
    s = load_settings(ROOT / "nonexistent.json")
    app = HarnessApp(app_root, s, local=True, model=ScriptedModelClient(REPLIES))
    session = app.start(app_root / "tasks" / "add_deallocate.json")
    assert session.status == "finished", session.reason
    assert session.fix_rounds == 1                       # first finish failed, then fixed
    rep = session.final_report
    assert rep["all_passed"], [(c["name"], c["output"]) for c in rep["checks"]]
    assert sorted(rep["changed"]) == ["model.py", "services.py"]
    assert {c["name"] for c in rep["checks"]} == {"acceptance", "build", "lint", "unit_tests",
                                                  "feature_tests"}
    assert rep["unfinished"] == []
    # the session can be reopened from disk
    assert app.store.load(session.id).final_report["all_passed"]


def test_disallowed_project_is_refused(app_root, tmp_path):
    bad = Task.load(app_root / "tasks" / "add_deallocate.json")
    bad.project = "someone-elses-repo"
    app = HarnessApp(app_root, load_settings(ROOT / "x.json"), local=True)
    with pytest.raises(HarnessError, match="not in projects.json"):
        app.check_project(bad)
