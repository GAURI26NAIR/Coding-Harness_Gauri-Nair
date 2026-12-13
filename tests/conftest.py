import json
from pathlib import Path

import pytest

from harness.task import Task


@pytest.fixture
def repo(tmp_path):
    """A tiny fake repository used as the agent's workspace."""
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (ws / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (ws / "notes.txt").write_text("hello\n")
    return ws


@pytest.fixture
def task(tmp_path):
    return Task(name="t", repo_url="", commit="", request="fix add",
                allowed_edits=["calc.py"],
                checks={"tests": "python -m pytest -q -p no:cacheprovider test_calc.py",
                        "fails": "echo boom; exit 3"},
                base_dir=tmp_path)


def act(tool, **args):
    return json.dumps({"thought": "", "tool": tool, "args": args})
