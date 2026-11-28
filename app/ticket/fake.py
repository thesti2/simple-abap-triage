"""In-memory ticket client for tests and offline local runs."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any


class FakeTicketClient:
    def __init__(self, project: str = "TRI", fail: bool = False, transitions: set[str] | None = None) -> None:
        self.project = project
        self.fail = fail
        self.transitions_available = {t.lower() for t in (transitions or {"resolved", "closed"})}
        self.created: dict[str, dict[str, Any]] = {}
        self.comments: list[tuple[str, str]] = []
        self.moves: list[tuple[str, str]] = []
        self.attachments: list[tuple[str, str]] = []
        self._n = itertools.count(1)

    def _check(self) -> None:
        if self.fail:
            raise RuntimeError("ticket system unavailable")

    def create(self, alert: dict[str, Any]) -> str:
        self._check()
        key = f"{self.project}-{next(self._n)}"
        self.created[key] = alert
        return key

    def comment(self, key: str, text: str) -> None:
        self._check()
        self.comments.append((key, text))

    def transition(self, key: str, name: str) -> bool:
        self._check()
        if name.lower() not in self.transitions_available:
            return False
        self.moves.append((key, name))
        return True

    def attach(self, key: str, path: Path) -> None:
        self._check()
        self.attachments.append((key, Path(path).name))

    def url(self, key: str) -> str:
        return f"https://jira.example/browse/{key}"
