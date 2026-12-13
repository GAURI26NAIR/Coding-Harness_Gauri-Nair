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


def _git(ws, *args):
    import subprocess
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=ws,
                   check=True, capture_output=True)


@pytest.fixture
def gitrepo(tmp_path):
    """A small two-module git repository for Stage 2 tests."""
    ws = tmp_path / "gitrepo"
    ws.mkdir()
    (ws / "inventory.py").write_text(
        "class OutOfStock(Exception):\n    pass\n\n\n"
        "class Stock:\n    def __init__(self, qty):\n        self.qty = qty\n\n"
        "    def reserve(self, n):\n        if n > self.qty:\n            raise OutOfStock(n)\n"
        "        self.qty -= n\n")
    (ws / "orders.py").write_text(
        "from inventory import Stock\n\n\n"
        "def place_order(stock: Stock, n):\n    stock.reserve(n)\n    return 'ok'\n")
    (ws / "test_orders.py").write_text(
        "from inventory import Stock\nfrom orders import place_order\n\n\n"
        "def test_place_order():\n    s = Stock(5)\n    assert place_order(s, 2) == 'ok'\n    assert s.qty == 3\n")
    _git(ws, "init", "-q")
    _git(ws, "add", ".")
    _git(ws, "commit", "-q", "-m", "start")
    return ws


@pytest.fixture
def gittask(tmp_path, gitrepo):
    import subprocess
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=gitrepo, capture_output=True,
                            text=True).stdout.strip()
    return Task(name="feat", repo_url="", commit=commit,
                request="Add a release(n) method to Stock in inventory.py and a cancel_order function in orders.py",
                allowed_edits=["inventory.py", "orders.py"],
                checks={"tests": "python -m pytest -q -p no:cacheprovider test_orders.py",
                        "slow": "sleep 30 & sleep 30; touch LATE_WRITE"},
                loop_checks=["tests"], base_dir=tmp_path)
