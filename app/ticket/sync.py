"""Keeps the ticket in step with the alert. Never raises: a ticket error must not block triage, fix or release."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.ticket.base import TicketClient
from app.ticket.format import status_comment

log = logging.getLogger(__name__)


def parse_status_map(text: str) -> dict[str, str]:
    """`RELEASED=Resolved,CLOSED=Closed` -> {"RELEASED": "Resolved", "CLOSED": "Closed"}."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        if "=" in part:
            status, name = part.split("=", 1)
            if status.strip() and name.strip():
                out[status.strip().upper()] = name.strip()
    return out


class TicketSync:
    def __init__(self, client: TicketClient, status_map: dict[str, str] | None = None) -> None:
        self.client = client
        self.status_map = status_map or {}

    def create(self, alert: dict[str, Any]) -> str | None:
        """Create the ticket and move it to the status mapped for the alert's current status (e.g. TRIAGED):
        that transition happened before the ticket existed, so the listener could not do it."""
        try:
            key = self.client.create(alert)
        except Exception:  # noqa: BLE001
            log.exception("creating ticket for %s failed", alert.get("alert_id"))
            return None
        self._move(key, str(alert.get("status") or ""))
        return key

    def _move(self, key: str, status: str) -> None:
        if not (name := self.status_map.get(status)):
            return
        try:
            if not self.client.transition(key, name):
                log.warning("ticket %s: no transition '%s' available for status %s", key, name, status)
        except Exception:  # noqa: BLE001
            log.exception("transition of ticket %s to '%s' failed", key, name)

    def url(self, key: str) -> str:
        return self.client.url(key)

    def comment(self, key: str | None, text: str) -> None:
        if not key:
            return
        try:
            self.client.comment(key, text)
        except Exception:  # noqa: BLE001
            log.exception("comment on ticket %s failed", key)

    def attach(self, key: str | None, path: Path) -> None:
        if not key:
            return
        try:
            self.client.attach(key, path)
        except Exception:  # noqa: BLE001
            log.exception("attaching %s to ticket %s failed", Path(path).name, key)

    def on_transition(self, alert: dict[str, Any], from_status: str | None, to_status: str, actor: str,
                      note: str) -> None:
        """Repository listener: comment every status change; run the mapped Jira transition, if any."""
        key = alert.get("ticket_key")
        if not key:
            return  # e.g. TRIAGED happens before the ticket is created
        self.comment(key, status_comment(from_status, to_status, actor, note))
        self._move(key, str(to_status))


def ticket_sync_from_settings(settings: Any) -> TicketSync | None:
    """TicketSync when all Jira settings are filled in, otherwise None (ticketing off)."""
    s = settings
    if not all([s.jira_base_url, s.jira_email, s.jira_api_token, s.jira_project_key, s.jira_issue_type]):
        return None
    from app.ticket.jira import JiraTicketClient

    client = JiraTicketClient(s.jira_base_url, s.jira_email, s.jira_api_token, s.jira_project_key, s.jira_issue_type)
    return TicketSync(client, parse_status_map(s.jira_status_map))
