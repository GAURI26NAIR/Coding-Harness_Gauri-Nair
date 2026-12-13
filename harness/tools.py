"""Repository tools. Every path is checked here, in application code, so the
model can only touch files inside the disposable workspace copy."""
from __future__ import annotations

import difflib
import fnmatch
import os
from pathlib import Path
from typing import List, Optional


class ToolError(Exception):
    """A tool request that could not be carried out (e.g. text not found)."""


class PermissionDenied(ToolError):
    """A tool request that is not allowed (outside the repo, file not editable)."""


def _fix_escapes(text: str) -> str:
    """Small models sometimes double-escape newlines, sending a literal backslash-n.
    If a multi-line looking string has no real newline, convert them."""
    if "\\n" in text and "\n" not in text:
        return text.replace("\\n", "\n").replace("\\t", "    ")
    return text


def _check_python(path: Path, text: str) -> None:
    """Refuse edits that would leave a .py file with a syntax error."""
    if path.suffix != ".py":
        return
    try:
        compile(text, str(path.name), "exec")
    except SyntaxError as e:
        raise ToolError(f"edit rejected, {path.name} would not be valid Python "
                        f"(line {e.lineno}: {e.msg}). File unchanged. Check indentation "
                        f"and copy 'old' exactly from read_file output.")


class RepositoryTools:
    def __init__(self, root: Path, allowed_edits: Optional[List[str]] = None,
                 max_file_chars: int = 20000):
        self.root = Path(root).resolve()
        # Glob patterns of files the model may change, e.g. ["model.py"].
        self.allowed_edits = allowed_edits or ["*"]
        self.max_file_chars = max_file_chars

    # ---- path safety -------------------------------------------------
    def _resolve(self, rel_path: str) -> Path:
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise ToolError("path must be a non-empty string")
        if os.path.isabs(rel_path):
            raise PermissionDenied(f"absolute paths are not allowed: {rel_path}")
        target = (self.root / rel_path).resolve()  # resolves '..' and symlinks
        if target != self.root and self.root not in target.parents:
            raise PermissionDenied(f"path is outside the allowed repository: {rel_path}")
        if ".git" in target.relative_to(self.root).parts:
            raise PermissionDenied("access to .git is not allowed")
        return target

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def _check_editable(self, rel: str) -> None:
        if not any(fnmatch.fnmatch(rel, pat) for pat in self.allowed_edits):
            raise PermissionDenied(f"editing {rel} is not permitted for this task "
                            f"(allowed: {', '.join(self.allowed_edits)})")

    # ---- tools ------------------------------------------------------
    def list_files(self, path: str = ".") -> str:
        base = self._resolve(path)
        if not base.is_dir():
            raise ToolError(f"not a directory: {path}")
        out = []
        for p in sorted(base.rglob("*")):
            rel = self._rel(p)
            if ".git" in Path(rel).parts or "__pycache__" in rel or not p.is_file():
                continue
            out.append(rel)
        return "\n".join(out) or "(empty)"

    def read_file(self, path: str) -> str:
        p = self._resolve(path)
        if not p.is_file():
            raise ToolError(f"file not found: {path}")
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > self.max_file_chars:
            text = text[: self.max_file_chars] + "\n...[FILE SHORTENED]"
        return text

    def search(self, pattern: str, path: str = ".") -> str:
        if not isinstance(pattern, str) or not pattern:
            raise ToolError("pattern must be a non-empty string")
        base = self._resolve(path)
        files = [base] if base.is_file() else sorted(base.rglob("*.py"))
        hits = []
        for f in files:
            if ".git" in f.parts:
                continue
            for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                if pattern in line:
                    hits.append(f"{self._rel(f)}:{n}: {line.strip()}")
        return "\n".join(hits[:200]) or "no matches"

    def edit_file(self, path: str, old: str, new: str) -> str:
        """Replace exactly one occurrence of `old` with `new`."""
        p = self._resolve(path)
        self._check_editable(self._rel(p))
        if not p.is_file():
            raise ToolError(f"file not found: {path}")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            raise ToolError("old and new must be strings and old must not be empty")
        old, new = _fix_escapes(old), _fix_escapes(new)
        text = p.read_text(encoding="utf-8")
        count = text.count(old)
        if count != 1:
            hint = ""
            if count == 0:
                first = old.strip("\n").split("\n")[0]
                lines = [l for l in text.split("\n") if l.strip()]
                close = difflib.get_close_matches(first, lines, n=3, cutoff=0.4)
                if close:
                    hint = " Did you mean one of these exact lines? " + " | ".join(repr(c) for c in close)
            raise ToolError(f"'old' text must appear exactly once in {path}, found {count} "
                            f"times. Copy complete lines exactly, including leading spaces.{hint}")
        updated = text.replace(old, new, 1)
        _check_python(p, updated)
        p.write_text(updated, encoding="utf-8")
        return f"edited {self._rel(p)}"

    def write_file(self, path: str, content: str) -> str:
        p = self._resolve(path)
        self._check_editable(self._rel(p))
        if not isinstance(content, str):
            raise ToolError("content must be a string")
        if p.exists():
            raise ToolError(f"{path} already exists. write_file only creates NEW files; "
                            "use edit_file to change an existing file.")
        content = _fix_escapes(content)
        _check_python(p, content)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {self._rel(p)} ({len(content)} chars)"
