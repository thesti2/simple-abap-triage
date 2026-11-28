"""Jira (Cloud / Service Management) ticket client over REST API v2 (plain wiki-markup text, no ADF).

Auth: basic auth with the account email + API token (id.atlassian.com -> Security -> API tokens).
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

import httpx

from app.ticket.format import ticket_description, ticket_summary


class JiraError(RuntimeError):
    pass


class JiraTicketClient:
    def __init__(self, base_url: str, email: str, api_token: str, project_key: str, issue_type: str,
                 labels: list[str] | None = None, timeout_s: float = 30, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.project_key, self.issue_type = project_key, issue_type
        self.labels = labels if labels is not None else ["abap-triage"]
        self._http = client or httpx.Client(timeout=timeout_s)
        self._auth = (email, api_token)

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        r = self._http.request(method, f"{self.base_url}/rest/api/2{path}", auth=self._auth,
                               headers={"Accept": "application/json", **kw.pop("headers", {})}, **kw)
        if r.status_code >= 400:
            raise JiraError(f"Jira {method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def create(self, alert: dict[str, Any]) -> str:
        labels = list(self.labels)
        if alert.get("category"):
            labels.append(f"triage-{alert['category'].lower()}")
        fields = {
            "project": {"key": self.project_key},
            "issuetype": {"name": self.issue_type},
            "summary": ticket_summary(alert),
            "description": ticket_description(alert),
            "labels": labels,
        }
        return self._call("POST", "/issue", json={"fields": fields})["key"]

    def comment(self, key: str, text: str) -> None:
        self._call("POST", f"/issue/{key}/comment", json={"body": text})

    def transition(self, key: str, name: str) -> bool:
        wanted = name.strip().lower()
        for t in self._call("GET", f"/issue/{key}/transitions").get("transitions", []):
            if wanted in (t.get("name", "").lower(), (t.get("to") or {}).get("name", "").lower()):
                self._call("POST", f"/issue/{key}/transitions", json={"transition": {"id": t["id"]}})
                return True
        return False

    def attach(self, key: str, path: Path) -> None:
        path = Path(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as f:
            self._call("POST", f"/issue/{key}/attachments", headers={"X-Atlassian-Token": "no-check"},
                       files={"file": (path.name, f, mime)})

    def url(self, key: str) -> str:
        return f"{self.base_url}/browse/{key}"
