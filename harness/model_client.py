"""Model clients. The model is asked to answer with ONE JSON object per turn:
{"thought": "...", "tool": "<tool name>", "args": {...}}"""
from __future__ import annotations

import json
import urllib.request
from typing import Dict, List


class ModelError(Exception):
    pass


class ModelClient:
    def request_action(self, messages: List[Dict[str, str]]) -> str:
        """Return the model's raw reply text."""
        raise NotImplementedError


class ScriptedModelClient(ModelClient):
    """Replays prepared replies. Used by the automated tests: no network, no API key."""

    def __init__(self, replies: List, repeat_last: bool = False):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.repeat_last = repeat_last
        self.calls: List[List[Dict[str, str]]] = []

    def request_action(self, messages):
        self.calls.append([dict(m) for m in messages])
        idx = len(self.calls) - 1
        if idx < len(self.replies):
            return self.replies[idx]
        if self.repeat_last and self.replies:
            return self.replies[-1]
        raise ModelError("scripted model has no more replies")


class OllamaClient(ModelClient):
    """Talks to a local Ollama server (default http://localhost:11434)."""

    def __init__(self, model: str, host: str = "http://localhost:11434",
                 timeout_s: int = 300, temperature: float = 0.0):
        self.model, self.host = model, host.rstrip("/")
        self.timeout_s, self.temperature = timeout_s, temperature

    def request_action(self, messages):
        body = json.dumps({"model": self.model, "messages": messages, "stream": False,
                           "format": "json",
                           "options": {"temperature": self.temperature}}).encode()
        req = urllib.request.Request(f"{self.host}/api/chat", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read())
        except Exception as e:  # network error, model missing, timeout...
            raise ModelError(f"Ollama request failed: {e}") from e
        return data.get("message", {}).get("content", "")
