from harness.navigation import Navigator
from harness.tools import RepositoryTools


def nav(ws, commit=None):
    return Navigator(RepositoryTools(ws), commit)


def test_find_symbols_methods_and_references(gitrepo):
    n = nav(gitrepo)
    assert "inventory.py:5: class Stock" in n.find_symbol("Stock")
    assert "inventory.py:9: def reserve" in n.find_symbol("reserve")
    refs = n.find_references("reserve")
    assert "orders.py:5:" in refs and "stock.reserve(n)" in refs
    assert "no definition" in n.find_symbol("does_not_exist")


def test_dependencies_both_directions(gitrepo):
    n = nav(gitrepo)
    inv = n.dependencies("inventory.py")
    assert "imported by: orders, test_orders" in inv
    orders = n.dependencies("orders.py")
    assert "imports (internal): inventory" in orders


def test_repo_map_is_compact_and_bounded(gitrepo):
    n = nav(gitrepo)
    m = n.repo_map()
    assert "inventory.py: class OutOfStock; class Stock(__init__, reserve)" in m
    assert "orders.py: def place_order(stock, n)" in m
    assert "SHORTENED" in n.repo_map(max_chars=20)


def test_git_state_shows_changes_against_start_commit(gitrepo):
    n = nav(gitrepo, "abc123")
    assert "(clean)" in n.git_status()
    (gitrepo / "orders.py").write_text((gitrepo / "orders.py").read_text() + "\nX = 1\n")
    st = n.git_status()
    assert " M orders.py" in st and "orders.py | " in st


def test_navigation_respects_path_rules(gitrepo):
    import pytest
    from harness.tools import ToolError
    with pytest.raises(ToolError):
        nav(gitrepo).dependencies("../outside.py")
