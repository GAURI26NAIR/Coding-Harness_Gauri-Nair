"""Context management: what the model sees each turn, kept under a size limit.

Layout of every request (in this order):
  1. TRUSTED system message: rules, tools, task, scope (allowed edits) and
     acceptance criteria. Never shortened or dropped.
  2. UNTRUSTED repository context: compact repo map + the most relevant files.
  3. History: the most recent steps in full; older steps compressed to one-line
     summaries; the oldest summaries dropped if still over budget.
Size is measured in characters (about 4 characters per token)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from .navigation import Navigator

UNTRUSTED_OPEN = "<<<UNTRUSTED {label}>>>"
UNTRUSTED_CLOSE = "<<<END UNTRUSTED>>>"
_MARKER = re.compile(r"<<<\s*(END\s+)?UNTRUSTED[^>]*>>>", re.IGNORECASE)

STOPWORDS = {"the", "and", "for", "with", "that", "this", "from", "must", "should", "when",
             "into", "only", "may", "not", "are", "add", "new", "use", "its", "any", "all",
             "existing", "change", "raise", "return", "returns", "function", "class", "file"}


def wrap_untrusted(label: str, text: str) -> str:
    """Mark text from the repository/tools as data. Marker look-alikes inside the
    text are neutralised so repository content cannot 'close' the block."""
    clean = _MARKER.sub("[marker removed]", text)
    return f"{UNTRUSTED_OPEN.format(label=label)}\n{clean}\n{UNTRUSTED_CLOSE}"


@dataclass
class ContextConfig:
    budget_chars: int = 24000        # whole request, ~6k tokens
    repo_map_chars: int = 3000
    selected_files: int = 2          # how many relevant files to include in full
    file_chars: int = 5000           # per selected file
    recent_full_entries: int = 6     # history entries kept verbatim


class ContextManager:
    def __init__(self, navigator: Optional[Navigator], config: Optional[ContextConfig] = None):
        self.nav = navigator
        self.cfg = config or ContextConfig()

    # ---- file selection -------------------------------------------------
    @staticmethod
    def keywords(text: str) -> List[str]:
        words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)
        out = []
        for w in words:
            for part in re.split(r"[._]", w):
                lw = part.lower()
                if len(lw) > 2 and lw not in STOPWORDS and lw not in out:
                    out.append(lw)
        return out

    def select_files(self, request: str, allowed_edits: List[str], limit: int = 3) -> List[str]:
        """Rank Python files by how well they match the request: file name, symbol
        names and word occurrences. Files the task may edit get a bonus."""
        if self.nav is None:
            return []
        import fnmatch
        kws = self.keywords(request)
        scored = []
        for p in self.nav.python_files():
            rel = self.nav._rel(p)
            if rel.startswith("test") or "/test" in rel:
                continue                     # tests are not where features go
            name = p.stem.lower()
            symbols = " ".join(self.nav.outline(p)).lower()
            body = p.read_text(errors="replace").lower()
            score = 0.0
            for k in kws:
                if k == name:
                    score += 5
                if re.search(rf"\b{re.escape(k)}\b", symbols):
                    score += 3
                score += min(body.count(k), 5) * 0.2
            if any(fnmatch.fnmatch(rel, pat) for pat in allowed_edits):
                score += 4
            scored.append((score, rel))
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [rel for s, rel in scored[:limit] if s > 0]

    # ---- history compression -----------------------------------------
    @staticmethod
    def summarize(entry: Dict) -> str:
        """One line for an old history entry."""
        c = entry["content"]
        if entry["role"] == "assistant":
            m = re.search(r'"tool"\s*:\s*"([^"]+)"', c)
            path = re.search(r'"path"\s*:\s*"([^"]+)"', c)
            return f"[earlier] you called {m.group(1) if m else '?'}" + \
                   (f" on {path.group(1)}" if path else "")
        first = c.strip().splitlines()[0] if c.strip() else ""
        status = "error" if ("ERROR" in c or "DENIED" in c or "FAILED" in c) else "ok"
        return f"[earlier result, {status}] {first[:100]}"

    # ---- build the request ---------------------------------------------
    def build(self, system: str, request: str, allowed_edits: List[str],
              history: List[Dict]) -> List[Dict[str, str]]:
        msgs: List[Dict[str, str]] = [{"role": "system", "content": system}]
        used = len(system)

        if self.nav is not None:
            parts = [wrap_untrusted("repo_map", self.nav.repo_map(self.cfg.repo_map_chars))]
            for rel in self.select_files(request, allowed_edits, self.cfg.selected_files):
                text = (self.nav.root / rel).read_text(errors="replace")
                if len(text) > self.cfg.file_chars:
                    text = text[: self.cfg.file_chars] + "\n...[FILE SHORTENED]"
                parts.append(wrap_untrusted(f"file {rel}", text))
            ctx = "Repository context (selected automatically):\n" + "\n".join(parts)
            msgs.append({"role": "user", "content": ctx})
            used += len(ctx)

        n = len(history)
        keep_from = max(0, n - self.cfg.recent_full_entries)
        rendered = []
        for i, e in enumerate(history):
            if i >= keep_from:
                rendered.append({"role": e["role"], "content": e["content"]})
            else:
                rendered.append({"role": "user" if e["role"] == "user" else "assistant",
                                 "content": self.summarize(e)})
        # merge compressed entries into one note to keep roles simple
        compressed = [r["content"] for r in rendered[:keep_from]]
        recent = rendered[keep_from:]
        budget_left = self.cfg.budget_chars - used - sum(len(r["content"]) for r in recent)
        dropped = 0
        while compressed and sum(len(c) + 1 for c in compressed) > max(budget_left, 0):
            compressed.pop(0)
            dropped += 1
        if compressed or dropped:
            note = "Summary of earlier steps:\n" + \
                   (f"[{dropped} older steps omitted]\n" if dropped else "") + "\n".join(compressed)
            msgs.append({"role": "user", "content": note})
        # if the recent entries alone exceed the budget, shorten the largest ones
        tail = [] if (recent and recent[-1]["role"] == "user") else \
            [{"role": "user", "content": "Reply with your next JSON action."}]
        mark = "\n...[SHORTENED FOR CONTEXT]"
        over = self.size(msgs) + self.size(recent) + self.size(tail) - self.cfg.budget_chars
        if over > 0:
            for r in sorted(recent, key=lambda r: -len(r["content"])):
                if over <= 0:
                    break
                cut = min(over + len(mark), len(r["content"]) - 200)
                if cut > len(mark):
                    r["content"] = r["content"][: len(r["content"]) - cut] + mark
                    over -= cut - len(mark)
        msgs.extend(recent)
        msgs.extend(tail)
        return msgs

    @staticmethod
    def size(messages: List[Dict[str, str]]) -> int:
        return sum(len(m["content"]) for m in messages)
