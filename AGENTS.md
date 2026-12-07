# AGENTS.md

Standing instructions for any agent working in this repository. Keep this file short: only rules that
apply to every task. Feature requirements go in `docs/features/`, never here.

## Project
ABAP dump triage: SAP sends dump / cancelled-job information to xMatters → xMatters calls the FastAPI
backend → a LangGraph pipeline stores the alert, classifies it (Developer / Functional / Basis) with RCA and
a fix proposal, and posts it to Slack → users chat with the agent per alert thread, can start a fix
sub-agent (SAP ADT MCP) that delivers an RCA + before/after test document → after user approval the agent
releases the TR for the move to UAT.

Overview and layout: [`README.md`](README.md). Phases, checklists, decisions: [`PLAN.md`](PLAN.md).

## Technology stack
- Source system: SAP ABAP (DEV), accessed by the agent through the SAP ADT MCP server
- Alerting: xMatters (configured manually; we only provide the webhook URL)
- Backend: Python 3.12, FastAPI, LangGraph (deterministic pipeline) + LangChain `create_agent` (chat, fix)
- Chat: Slack (behind a `ChatClient` interface so Google Chat can be added later)
- Hosting: GCP (Cloud Run, Cloud SQL, Secret Manager, Artifact Registry)
- Observability: LangSmith

## Standing rules
1. **Keep it simple.** Build the smallest thing that delivers the core function; extend later.
2. **No private information in markdown files** (README, PLAN, docs, feature specs): no TR numbers, GCP project
   id, SAP system id / client / user, package, bucket names, URLs with keys. Use `<PLACEHOLDER>`s; real values
   live only in git-ignored files (`.env`, `terraform.tfvars`, `backend.hcl`). Avoid them in committed code too.
3. **Terraform for all GCP resources.** New APIs, IAM, buckets, Cloud Run settings go into `infra/terraform`,
   not `gcloud` / Console (exceptions are listed in `PLAN.md` § Decisions).
4. **ABAP objects:** create / change them in the SAP DEV system with the SAP ADT tools and keep a copy in
   the `ABAP/` folder (abapGit-style file names) in sync with every change.
5. **Sending to chat is deterministic.** Alert posting must not depend on an LLM decision; alerts are stored
   in the persistent DB so the agent can refer to them later.
6. **Approval and TR release are code, not AI decisions** (status rules in `app/actions.py` / `app/status.py`).
7. **When releasing a TR, mention only the root TR** in the chat space.
8. **Test every change.** Offline unit tests (`uv run pytest`) must pass; add tests for new behaviour and
   update the feature's success checklist.

## Working on a feature
- Each feature has a spec in [`docs/features/`](docs/features/); copy
  [`_TEMPLATE.md`](docs/features/_TEMPLATE.md) to start a new one. Read the relevant spec before working on
  a feature, and tick its checklist when done.
- If a request is not covered by a spec, ask whether to write one first (small changes can skip this).
- Rough ideas that are not decided yet: `TBD.md` (backlog, not instructions).

| Spec | Status |
|---|---|
| [`mvp-triage.md`](docs/features/mvp-triage.md) – original MVP brief (Phases 1–3) | done |
| [`ticketing-jira.md`](docs/features/ticketing-jira.md) – Jira ticket per alert, backend first | done |
| [`ticketing-first.md`](docs/features/ticketing-first.md) – redesign: xMatters → Jira → AI | draft |
| [`eval-triage.md`](docs/features/eval-triage.md) – eval: team routing + solution accuracy (LLM judge) | done |
| [`adt-cloud-run.md`](docs/features/adt-cloud-run.md) – ADT via BTP Integration Suite + Cloud Connector, worker on Cloud Run, principal propagation | draft |
