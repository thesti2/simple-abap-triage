# Feature: <short name>

- **Status:** draft | ready | in progress | done
- **Owner:** <role or team, no personal data>
- **Related:** <links to PLAN.md sections, other specs, issues>

> Copy this file to `docs/features/<feature-name>.md`, fill it in, and add a row to the spec table in
> `AGENTS.md`. Delete hint lines (like this one) when done. No private information (TR numbers,
> system ids, project ids, URLs with keys) – use `<PLACEHOLDER>`s.

## Goal
<One or two sentences: what problem this solves and for whom.>

## Flow
<Step by step what happens, from trigger to result. Mention which component does each step
(SAP / xMatters / backend / pipeline / chat agent / fix agent / Slack).>

1. ...
2. ...

## Requirements
- <Must-have behaviour>
- <Must-have behaviour>

## Out of scope
- <What this feature deliberately does not do (keeps the MVP small)>

## Design notes
<Optional: affected files / modules, new DB fields or statuses, new endpoints, new GCP resources
(→ Terraform), new ABAP objects (→ also copy to `ABAP/`), LLM vs deterministic parts.>

## Open questions
- [ ] <Question to decide before or during the build>

## Success checklist
<Each item must be testable. Say how it is verified: unit test, live test, manual check in Slack / SAP.>

- [ ] <Condition> – verified by <test / manual step>
- [ ] Unit tests added and `uv run pytest` passes
- [ ] Docs updated (README / runbook / PLAN.md) if behaviour or setup changed
- [ ] No private information in committed files
