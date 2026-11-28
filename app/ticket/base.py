"""Ticket abstraction. The backend only talks to this interface (Jira now; ServiceNow possible later)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class TicketClient(Protocol):
    def create(self, alert: dict[str, Any]) -> str:
        """Create a ticket for the (triaged) alert; return its key, e.g. `TRI-12`."""
        ...

    def comment(self, key: str, text: str) -> None:
        """Add a comment to the ticket."""
        ...

    def transition(self, key: str, name: str) -> bool:
        """Move the ticket by transition name or target status name. False if no such transition is available."""
        ...

    def attach(self, key: str, path: Path) -> None:
        """Attach a file (e.g. the fix test document) to the ticket."""
        ...

    def url(self, key: str) -> str:
        """Browser link to the ticket."""
        ...
