# Feature: Ticket-first triage (redesign)

- **Status:** draft (start after [`ticketing-jira.md`](ticketing-jira.md) is done)
- **Owner:** triage team
- **Related:** [`ticketing-jira.md`](ticketing-jira.md), `TBD.md` item 1

## Goal
Make the ticket the entry point and official record. xMatters creates the Jira ticket, and Jira triggers the
AI. This way tickets from any source (SAP alerts, manual tickets, other monitoring) get triaged the same way.

## Flow
1. SAP → xMatters → Jira ticket (xMatters' built-in Jira integration).
2. A Jira webhook (admin webhook, which doesn't count against the Free plan's automation quota) calls a new
   backend endpoint, e.g. `/webhooks/jira`.
3. The backend reads the ticket, maps it to an alert and runs the existing pipeline (classify → update ticket →
   Slack).
4. Ticket comments / transitions made in Jira flow back to the alert.

## Requirements
- <to be detailed>

## Out of scope
- <to be detailed>

## Design notes
- The data needed for triage (program, variant, runtime error, job log) must survive the xMatters → Jira field
  mapping: custom fields or a structured description; long dumps as attachment.
- Duplicate protection: ticket key ↔ alert id.

## Open questions
- [ ] Keep `/webhooks/xmatters` as a fallback, or remove it?
- [ ] Which Jira events trigger the AI (create only, or also comments such as "fix it")?

## Success checklist
- [ ] <to be detailed>
