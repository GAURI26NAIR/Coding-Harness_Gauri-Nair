"""Repository navigation: simple language-aware tools built on Python's `ast` module.
They find modules, symbols (classes/functions/methods), references and imports,
and report Git state. All paths go through RepositoryTools' path checks."""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from .tools import RepositoryTools, ToolError


class Navigator:
    def __init__(self, tools: RepositoryTools, start_commit: Optional[str] = None):
        self.tools = tools
        self.root = tools.root
        self.start_commit = start_commit

    # ---- helpers ------------------------------------------------------
    def python_files(self) -> List[Path]:
        return [p for p in sorted(self.root.rglob("*.py"))
                if ".git" not in p.parts and "__pycache__" not in p.parts]

    def _parse(self, path: Path):
        try:
            return ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            return None

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def _module_name(self, p: Path) -> str:
        return self._rel(p)[:-3].replace("/", ".")

    # ---- symbols ------------------------------------------------------
    def outline(self, path: Path) -> List[str]:
        """Top-level classes (with methods) and functions of one file."""
        tree = self._parse(path)
        if tree is None:
            return ["(syntax error)"]
        out = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [n.name for n in node.body
                           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                out.append(f"class {node.name}" + (f"({', '.join(methods)})" if methods else ""))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append(f"def {node.name}({', '.join(a.arg for a in node.args.args)})")
        return out

    def repo_map(self, max_chars: int = 3000) -> str:
        """Compact map: one line per Python file with its symbols."""
        lines = []
        for p in self.python_files():
            lines.append(f"{self._rel(p)}: {'; '.join(self.outline(p)) or '-'}")
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...[REPO MAP SHORTENED]"
        return text

    def find_symbol(self, name: str) -> str:
        """Where is a class/function/method defined? Returns path:line and signature."""
        if not isinstance(name, str) or not name.strip():
            raise ToolError("name must be a non-empty string")
        hits = []
        for p in self.python_files():
            tree = self._parse(p)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                        and node.name == name:
                    kind = "class" if isinstance(node, ast.ClassDef) else "def"
                    src = p.read_text(errors="replace").splitlines()[node.lineno - 1].strip()
                    hits.append(f"{self._rel(p)}:{node.lineno}: {kind} {name}  |  {src}")
        return "\n".join(hits) or f"no definition of '{name}' found"

    def find_references(self, name: str) -> str:
        """Where is a name used (calls, attribute access, imports)?"""
        if not isinstance(name, str) or not name.strip():
            raise ToolError("name must be a non-empty string")
        hits = []
        for p in self.python_files():
            tree = self._parse(p)
            if tree is None:
                continue
            lines = p.read_text(errors="replace").splitlines()
            seen = set()
            for node in ast.walk(tree):
                ln = None
                if isinstance(node, ast.Name) and node.id == name:
                    ln = node.lineno
                elif isinstance(node, ast.Attribute) and node.attr == name:
                    ln = node.lineno
                elif isinstance(node, ast.ImportFrom) and any(a.name == name for a in node.names):
                    ln = node.lineno
                if ln and ln not in seen:
                    seen.add(ln)
                    hits.append(f"{self._rel(p)}:{ln}: {lines[ln - 1].strip()}")
        return "\n".join(hits[:100]) or f"no references to '{name}' found"

    # ---- dependencies --------------------------------------------------
    def imports_of(self, path: Path) -> List[str]:
        tree = self._parse(path)
        mods = []
        if tree is None:
            return mods
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.append(node.module)
        return sorted(set(mods))

    def dependency_graph(self) -> Dict[str, List[str]]:
        """Internal module -> internal modules it imports."""
        files = self.python_files()
        internal = {self._module_name(p) for p in files}
        return {self._module_name(p): [m for m in self.imports_of(p) if m in internal]
                for p in files}

    def dependencies(self, path: str) -> str:
        p = self.tools._resolve(path)
        if p.suffix != ".py" or not p.is_file():
            raise ToolError(f"not a Python file: {path}")
        graph = self.dependency_graph()
        me = self._module_name(p)
        uses = graph.get(me, [])
        used_by = sorted(m for m, deps in graph.items() if me in deps)
        external = [m for m in self.imports_of(p) if m not in graph]
        return (f"module {me}\n  imports (internal): {', '.join(uses) or '-'}\n"
                f"  imports (external): {', '.join(external) or '-'}\n"
                f"  imported by: {', '.join(used_by) or '-'}")

    # ---- git ------------------------------------------------------------
    def git_status(self) -> str:
        def git(*a):
            r = subprocess.run(["git", *a], cwd=self.root, capture_output=True, text=True)
            return r.stdout.rstrip()
        head = git("rev-parse", "--short", "HEAD") or "(no commits)"
        status = git("status", "--porcelain", "--untracked-files=all") or "(clean)"
        stat = git("diff", "--stat") or "(no changes to tracked files)"
        start = f"\nstart commit: {self.start_commit[:10]}" if self.start_commit else ""
        return f"HEAD: {head}{start}\nstatus:\n{status}\ndiff stat:\n{stat}"
