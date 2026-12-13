"""Cancellation token. Set by Ctrl+C, by `harness cancel <id>` (a flag file),
or by tests. Everything that can block (model request, command) polls it."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional


class Cancelled(Exception):
    pass


class CancelToken:
    def __init__(self, flag_file: Optional[Path] = None):
        self._event = threading.Event()
        self.flag_file = Path(flag_file) if flag_file else None

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        if not self._event.is_set() and self.flag_file and self.flag_file.exists():
            self._event.set()
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise Cancelled("cancelled by user")
