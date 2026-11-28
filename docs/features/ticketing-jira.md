# Feature: Jira ticketing (backend first)

- **Status:** done (agent tools via the Atlassian Rovo MCP server: not started)
- **Owner:** triage team
- **Setup:** [`../jira-setup.md`](../jira-setup.md) (where to get the `JIRA_*` values)
- **Related:** `TBD.md` item 1 (traceability), [`ticketing-first.md`](ticketing-first.md) (later redesign),
  [`PLAN.md`](../../PLAN.md)

## Goal
Every SAP alert gets a ticket in Jira Service Management (Cloud, Free plan). The ticket keeps a full history:
triage result, status changes, fix test document, root cause analysis, approval and the released TR. That
makes the incident traceable outside Slack.

## Flow
1. SAP → xMatters → backend `/webhooks/xmatters` (unchanged).
2. Alert pipeline (LangGraph): persist → classify → persist triage → **create Jira ticket** → post to Slack.
   The Slack card links to the ticket.
3. Every status change of the alert (Slack buttons, chat agent, fix worker) adds a **comment** to the ticket.
   Mapped statuses also run a **Jira transition** (e.g. RELEASED → Resolved).
4. The fix worker **attaches** the before/after screenshots and the test document to the ticket and adds the
   root cause analysis as a comment.
5. On release, the ticket names only the **root TR** (same rule as the chat).

## Requirements
- Ticket sync is deterministic code using the Jira REST API v2. No LLM decides whether a ticket is written.
- A Jira error never blocks triage, Slack posting, the fix or the release. It is logged and the alert continues.
- With the Jira settings empty, ticketing is off (like Slack falling back to the fake chat client).
- Settings in `.env` / Secret Manager only: `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`,
  `JIRA_PROJECT_KEY`, `JIRA_ISSUE_TYPE`, optional `JIRA_STATUS_MAP` (e.g. `RELEASED=Resolved,CLOSED=Closed`;
  matches a transition name or its target status name).
- Existing databases get the new `ticket_key` column automatically at startup.

## Out of scope
- **Ticket first** (xMatters → Jira → Jira webhook → AI): see [`ticketing-first.md`](ticketing-first.md).
- Inbound Jira webhooks (changes made in Jira flowing back to the alert).
- Giving the chat agent Jira tools through the Atlassian Rovo MCP server. This is an optional later step:
  the smoke test comes first, because Free-plan MCP access has known issues.

## Design notes
- `app/ticket/`: `TicketClient` protocol (`base.py`), `JiraTicketClient` (`jira.py`, httpx, basic auth with
  email + API token), `FakeTicketClient` for tests (`fake.py`), ticket text (`format.py`), `TicketSync`
  status listener (`sync.py`).
- `Repository.transition` (`app/db.py`) calls registered listeners after commit. The backend registers
  `TicketSync`; the fix worker registers it only when it uses the database directly. Through the worker API,
  the backend already sees the transition.
- The pipeline gets a `create_ticket` node before `post_to_chat` (`app/pipeline/alert_graph.py`).
- Terraform: `JIRA_API_TOKEN` as a Secret Manager secret, the other keys as Cloud Run env vars.

## Open questions
- [ ] Issue type name in the JSM project (e.g. `[System] Incident` or `Task`), to be set in `.env`.
- [ ] Workflow transition names for the status map, to be read from the project once it exists.
- [ ] Does the Rovo MCP server work on the Free site (for the later agent step)?

## Success checklist
- [x] Pipeline creates a ticket and stores `ticket_key`; the Slack card links to it – unit test
- [x] Jira failure still triages and posts to Slack – unit test
- [x] Each status change adds a comment; mapped statuses call a transition – unit test
- [x] Fix worker attaches files and the RCA comment; release comment names only the root TR – unit test
- [x] Ticketing off when not configured; existing DB gets `ticket_key` column – unit test
- [x] `uv run pytest` passes (106 passed)
- [x] Live test against the Jira site: create, comment, transition, attach – `uv run pytest -m live` (2026-11-28)
- [x] End to end: `scripts/send_alert.py div0 --new-id` → ticket with triage text → fix → approve → release
      shows on the ticket – manual (2026-11-28, local backend + worker: ticket created with triage text, card
      linked, failed first attempt + retry commented, 3 attachments + RCA, approval, release; ticket ended in the
      status mapped for RELEASED)
- [x] Terraform adds the Jira secret and env vars – applied on GCP 2026-11-28 (Cloud Run test passed)
- [x] Docs updated (README, runbook, `.env.example`); no private information in committed files
