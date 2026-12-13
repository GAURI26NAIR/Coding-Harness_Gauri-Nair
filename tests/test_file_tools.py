import pytest

from harness.tools import RepositoryTools, ToolError


def test_list_read_search_edit(repo):
    t = RepositoryTools(repo, ["calc.py"])
    assert "calc.py" in t.list_files()
    assert "return a - b" in t.read_file("calc.py")
    assert "calc.py:2:" in t.search("a - b")
    t.edit_file("calc.py", "a - b", "a + b")
    assert "return a + b" in (repo / "calc.py").read_text()


@pytest.mark.parametrize("bad", ["../outside.txt", "/etc/passwd", "sub/../../x", ".git/config"])
def test_rejects_paths_outside_repo(repo, bad):
    (repo.parent / "outside.txt").write_text("secret")
    t = RepositoryTools(repo)
    with pytest.raises(ToolError):
        t.read_file(bad)


def test_rejects_symlink_escape(repo):
    (repo.parent / "secret.txt").write_text("secret")
    (repo / "link.txt").symlink_to(repo.parent / "secret.txt")
    with pytest.raises(ToolError):
        RepositoryTools(repo).read_file("link.txt")


def test_edit_outside_allowed_files_is_refused(repo):
    t = RepositoryTools(repo, ["calc.py"])
    with pytest.raises(ToolError, match="not permitted"):
        t.edit_file("test_calc.py", "5", "-1")
    assert "== 5" in (repo / "test_calc.py").read_text()


def test_edit_requires_unique_match(repo):
    with pytest.raises(ToolError, match="exactly once"):
        RepositoryTools(repo).edit_file("calc.py", "not there", "x")


def test_edit_that_breaks_python_is_rejected_and_file_unchanged(repo):
    before = (repo / "calc.py").read_text()
    with pytest.raises(ToolError, match="not be valid Python"):
        RepositoryTools(repo).edit_file("calc.py", "    return a - b\n", "  return a + b\n x = (\n")
    assert (repo / "calc.py").read_text() == before


def test_double_escaped_newlines_are_normalised(repo):
    RepositoryTools(repo).edit_file("calc.py", "def add(a, b):",
                                    "def add(a, b):\\n    # adds\\n    pass\\n")
    text = (repo / "calc.py").read_text()
    assert "    # adds\n" in text and "\\n" not in text


def test_permission_errors_are_permission_denied(repo):
    from harness.tools import PermissionDenied
    with pytest.raises(PermissionDenied):
        RepositoryTools(repo, ["calc.py"]).write_file("notes.txt", "x")


def test_write_file_cannot_overwrite_existing_file(repo):
    with pytest.raises(ToolError, match="already exists"):
        RepositoryTools(repo).write_file("calc.py", "x = 1\n")
    assert "def add" in (repo / "calc.py").read_text()


def test_failed_edit_suggests_closest_line(repo):
    with pytest.raises(ToolError, match="def add\\(a, b\\):"):
        RepositoryTools(repo).edit_file("calc.py", "def add(x):\n", "y")
