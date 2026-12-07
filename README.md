# Simple ABAP Triage

AI-assisted triage for failed SAP background jobs. When a job is cancelled in SAP (for example by an ABAP short
dump), the system:

1. **detects** the cancelled job in SAP and sends its details (program, variant, job log, dump) to **xMatters**,
2. **classifies** the incident with an LLM: who should handle it (**Developer** = program bug, **Functional** = data
   issue, **Basis** = system / connection issue), the **root cause** and a **recommendation**,
3. **posts** an alert card to a **Slack** channel, where the team can ask the AI about the alert in its thread,
4. on request, lets a **fix agent** reproduce and fix a program bug in the SAP DEV system, and upload a **PDF test
   document** (RCA, code diff, before/after SAP screenshots) to the thread,
5. after a human **approval** in Slack, **releases the transport request (TR)** for import into the next environment,
6. keeps a **Jira Service Management ticket** per alert in step (optional): triage result, a comment for every status
   change, mapped Jira statuses, the test document and the released TR - see
   [`docs/features/ticketing-jira.md`](docs/features/ticketing-jira.md) and [`docs/jira-setup.md`](docs/jira-setup.md).

Humans stay in control: the AI never releases a transport without an explicit approval, and the fix agent only
changes the custom program named in the alert.

> Scope: an MVP built step by step (see [`PLAN.md`](PLAN.md) for phases and success checklists).

---

## Workflow

```mermaid
sequenceDiagram
    autonumber
    participant SAP as SAP DEV<br/>(ABAP)
    participant XM as xMatters
    participant BE as Backend<br/>(FastAPI + LangGraph)
    participant DB as Database<br/>(alerts, history, chat memory)
    participant SL as Slack<br/>(triage channel)
    participant JI as Jira Service<br/>Management (optional)
    actor U as Support team
    participant FW as Fix worker<br/>(workstation + ADT MCP)

    SAP->>SAP: ZTRIAGE_JOB_MONITOR (every 5 min)<br/>finds cancelled jobs + dump + job log
    SAP->>XM: POST alert JSON
    XM->>BE: POST /webhooks/xmatters (token)
    BE->>DB: store alert (NEW)
    BE->>BE: LLM classification<br/>(category, root cause, recommendation)
    BE->>DB: TRIAGED
    BE->>JI: create ticket (triage text, labels, mapped status)
    BE->>SL: alert card with ticket link (one thread per alert)
    U->>SL: "@abap-triage what is the root cause?"
    SL->>BE: mention / button click
    BE-->>SL: answer from stored alert data (chat agent)
    U->>SL: click "Fix it" (Developer alerts only)
    BE->>DB: FIX_REQUESTED
    BE->>JI: comment (+ mapped status) - on every status change
    FW->>DB: pick up request
    FW->>SAP: reproduce (before) -> code fix -> activate -> reproduce (after) -> ATC
    FW->>SL: PDF test document + screenshots + "Approve / Reject"
    FW->>JI: attach PDF + screenshots, RCA comment
    FW->>DB: FIX_READY
    U->>SL: click "Approve and release TR"
    BE->>DB: APPROVED
    FW->>SAP: release TR
    FW->>DB: RELEASED
    FW->>SL: "TR released - ready for import"
```

### Architecture

```mermaid
flowchart LR
    subgraph SAPDEV["SAP DEV system"]
        MON["ZTRIAGE_JOB_MONITOR<br/>ZCL_TRIAGE_JOB_MONITOR"]
        DEMO["ZTRIAGE_DEMO_BUG<br/>(demo program)"]
        RUN["ZCL_TRIAGE_RUNNER<br/>Z_TRIAGE_TR_RELEASE"]
    end

    XM["xMatters<br/>(HTTP trigger + flow)"]

    subgraph GCP["Google Cloud (Terraform)"]
        CR["Cloud Run<br/>FastAPI backend<br/>alert pipeline + chat agent"]
        SQL[("Cloud SQL<br/>PostgreSQL")]
        SM["Secret Manager"]
    end

    subgraph WS["Developer workstation"]
        FW["Fix worker<br/>(fix agent + TR release)"]
        MCP["Eclipse ADT<br/>MCP server"]
    end

    SLACK["Slack<br/>triage channel"]
    JIRA["Jira Service Management<br/>(ticket per alert, optional)"]
    LLM["LLM via OpenRouter"]
    LS["LangSmith<br/>(tracing)"]

    MON -- "HTTPS (SM59)" --> XM
    XM -- "webhook" --> CR
    CR <--> SQL
    SM -.-> CR
    CR <-- "Web API / events" --> SLACK
    CR -- "REST API: create, comment, transition" --> JIRA
    FW -- "attachments" --> JIRA
    CR --> LLM
    FW <-- "HTTPS worker API (443)" --> CR
    FW --> SLACK
    FW --> LLM
    FW --> MCP
    MCP -- "ADT" --> SAPDEV
    CR -.-> LS
    FW -.-> LS
```

Why the fix worker runs on a workstation: the SAP ADT MCP server runs inside Eclipse and is only reachable on the
local machine, logged on to SAP DEV. Cloud Run never connects into the company network; the worker only makes
outbound connections (Cloud Run worker API, Slack, Jira, LLM, local MCP).

### Alert status lifecycle

```mermaid
stateDiagram-v2
    [*] --> NEW: alert received
    NEW --> TRIAGED: classified + posted to Slack
    TRIAGED --> FIX_REQUESTED: "Fix it" (Developer alerts only)
    FIX_REQUESTED --> FIX_IN_PROGRESS: fix worker starts
    FIX_IN_PROGRESS --> FIX_READY: after-run finishes
    FIX_IN_PROGRESS --> FIX_FAILED: not reproducible / fix did not help
    FIX_FAILED --> FIX_REQUESTED: retry
    FIX_READY --> APPROVED: human approval
    FIX_READY --> REJECTED: human rejection
    REJECTED --> FIX_REQUESTED: new attempt
    APPROVED --> RELEASED: TR released
    RELEASED --> CLOSED
    TRIAGED --> CLOSED
```

Every transition is validated in code and logged with actor and timestamp (`alert_events`). With Jira on, every
transition also becomes a ticket comment, and statuses listed in `JIRA_STATUS_MAP` (e.g.
`TRIAGED=Pending,FIX_IN_PROGRESS=Work in progress,REJECTED=Pending,RELEASED=Completed`) move the ticket.

---

## Technology stack

| Area | Technology | Used for |
|---|---|---|
| Source system | **SAP ABAP** (S/4HANA DEV) | Demo program, job monitor, runner, TR release (function module) |
| SAP access for the AI | **Eclipse ADT MCP server** + `langchain-mcp-adapters` | Read / edit / check / activate code, run ABAP Unit, ATC, transports |
| Alerting | **xMatters** | Receives SAP alerts (HTTP trigger), forwards them to the backend webhook |
| Backend | **Python 3.12**, **FastAPI**, Uvicorn | Webhook, Slack endpoints, background processing |
| Agent framework | **LangGraph** (`StateGraph`) | Deterministic alert pipeline: store → classify → post |
| | **LangChain `create_agent`** | Chat agent (Slack Q&A + actions) and fix sub-agent (guarded ADT tools) |
| LLM | **OpenRouter** (OpenAI-compatible API, model configurable) | Classification (structured output), chat, code fix, RCA |
| Chat | **Slack** app (`slack_bolt`, Block Kit) | Alert cards, threads, buttons, file upload; Socket Mode locally, HTTP on Cloud Run |
| Ticketing | **Jira Service Management** (Cloud, Free plan), REST API v2 via `httpx` | Optional ticket per alert: triage text, status comments, mapped statuses, attachments |
| Database | **SQLAlchemy**; SQLite locally, **Cloud SQL PostgreSQL** in GCP | Alerts, status history; LangGraph checkpointer for chat memory per thread |
| Observability | **LangSmith** | Traces of pipeline, chat agent and fix agent runs |
| Cloud | **Google Cloud**: Cloud Run, Cloud SQL, Secret Manager, Artifact Registry | Hosting the backend |
| Infrastructure as code | **Terraform** | All GCP resources (with a `paused` toggle to save cost) |
| Reports | Playwright (SAP GUI for HTML + PDF printing), Pillow | PDF test document with real SAP screenshots: before = dump in ST22, after = result screen (text images as fallback; HTML if PDF printing fails) |
| Tooling | `uv`, pytest | Dependencies, unit and live tests |

### Design choices
- **LangGraph vs `create_agent`:** the alert pipeline must be deterministic, so it is a small fixed LangGraph graph
  with a single structured-output LLM step. Open-ended work (chatting, fixing code) uses `create_agent`.
- **Approval and release are code, not AI decisions:** status rules are enforced in one place (`app/actions.py`,
  `app/status.py`) for buttons and chat alike.
- **Guarded fix agent:** only the alert's custom (Z/Y) program, the transport chosen by the worker, a limited
  number of edits, activation only after a clean syntax check. A fix only counts if the reproduce run finishes.
- **Reproducing via ABAP Unit:** the ADT MCP cannot run programs, but it can run unit tests. A local helper class
  runs the program + variant as a real background job and reports status, job log, list output and dump.
- **Ticket sync is deterministic:** the backend writes to Jira in plain code (REST), from one status listener on the
  repository, so buttons, chat and the worker all update the ticket the same way. A Jira error never blocks triage,
  the fix or the release. The ticket system sits behind a `TicketClient` interface, so ServiceNow could be added.
- **Fallbacks:** if the LLM is unavailable, alerts are classified by rules and the bot answers with stored data.
- **No private data in the repository:** system ids, transports, project ids, tokens live only in git-ignored
  `.env` / `terraform.tfvars` / `backend.hcl` (key list: [`.env.example`](.env.example)).

---

## Repository layout

```
ABAP/                 copies of all ABAP objects created in SAP (abapGit-style file names)
app/
  main.py             FastAPI app: /webhooks/xmatters, /slack/events, /slack/interactions, /health
  pipeline/           LangGraph alert pipeline + classifier (LLM + rule fallback)
  agents/             chat agent (create_agent + DB tools, memory per Slack thread)
  fix/                fix worker: ADT MCP gateway, reproduce (evidence), fix agent, report, TR release
  chat/               ChatClient interface, Slack client + Block Kit cards, fake client for tests
  ticket/             Jira ticket client + status sync (optional; off without JIRA_* settings)
  actions.py          fix / approve / reject rules (shared by buttons and chat)
  db.py, status.py    persistence and status lifecycle
infra/terraform/      GCP infrastructure (Cloud Run, Cloud SQL, Secret Manager, Artifact Registry)
docs/                 xMatters payload contract, Slack + Jira setup, app manifest, runbook
  features/           feature specs (one file per feature; start from _TEMPLATE.md)
scripts/              smoke tests (OpenRouter, ADT MCP), send a test alert
tests/                unit tests (offline) and live tests (-m live)
```

## Getting started (local)

Prerequisites: `uv`, a filled `.env` (see [`.env.example`](.env.example)), a Slack app
([`docs/slack-setup.md`](docs/slack-setup.md)), and for fixes Eclipse with the ADT MCP server logged on to SAP DEV.
Optional: a Jira Service Management project ([`docs/jira-setup.md`](docs/jira-setup.md)); without the `JIRA_*`
settings, ticketing is off.

```bash
uv sync                                        # install dependencies
uv run pytest                                  # unit tests (no external calls)
uv run uvicorn app.main:app --port 8000        # backend (Slack Socket Mode)
uv run python -m app.fix.worker                # fix worker (second terminal)
uv run python scripts/send_alert.py div0 --new-id   # send a test alert like xMatters would
uv run python -m app.pipeline.evaluation      # triage eval: team routing + solution accuracy (LLM judge)
uv run python -m app.pipeline.evaluation --langsmith  # same, recorded as LangSmith experiment (--no-judge: routing only)
```

More: [`docs/runbook.md`](docs/runbook.md) (local operation), [`infra/terraform/README.md`](infra/terraform/README.md)
(GCP deploy, pause, destroy), [`docs/xmatters-contract.md`](docs/xmatters-contract.md) (alert payload).

## Evaluation

The triage eval measures two things on a fixed set of synthetic cancelled-job payloads
(spec: [`docs/features/eval-triage.md`](docs/features/eval-triage.md)):

| Check | How | Target |
|---|---|---|
| **Routing:** right team (Developer / Functional / Basis) | category vs expected team; accuracy, per-team precision/recall, confusion matrix | ≥ 90 % accuracy |
| **Solution:** accurate root cause + fix | LLM judge compares `root_cause` + `recommendation` with a per-case reference; scores RCA 1–5, fix 1–5, flags hallucination; pass = both ≥ 4 and no hallucination | ≥ 80 % pass rate |

**Eval set** – `tests/fixtures/eval_classification.json`, 20 cases (7 / 6 / 7). Each case has the alert payload
(or a `fixture` pointing to a demo payload file), the `expected` team and a `reference`:

```json
"reference": {
  "root_cause": "The RFC destination called at ... line 73 is not defined.",
  "must_mention": ["the RFC destination does not exist", "create or correct it in SM59 and test the connection"]
}
```

Synthetic data only. Real dumps need Data Owner / AI CoE authorisation and anonymisation first.

**Run**

```bash
uv run python -m app.pipeline.evaluation               # routing + solution judge, report in the console
uv run python -m app.pipeline.evaluation --no-judge    # routing only (cheaper)
uv run python -m app.pipeline.evaluation --langsmith   # same, also recorded as LangSmith experiment
uv run pytest -m live -k eval                          # live tests: targets met + judge rejects a wrong answer
```

The command exits non-zero when a target is missed. The judge model is `JUDGE_MODEL` (empty = `MODEL`); use a
different model than the classifier to reduce self-grading bias.

**LangSmith** – `--langsmith` syncs the dataset `abap-triage-classification` (adds new cases, updates changed ones
by `case_id`) and runs an experiment named `triage-eval-<id>`. Open it under *Datasets → abap-triage-classification
→ Experiments*; the scores are columns `correct_category`, `rca_score`, `fix_score`, `solution_pass` (judge
reasoning is the comment on `rca_score`). The evaluators are Python functions in `app/pipeline/evaluation.py`,
run by the SDK, so they do not appear in LangSmith's *Evaluators* tab. Compare experiments side by side after
changing the prompt or model.

**Adding a case** – append an entry to the eval set with `id`, `expected`, `alert` (fields merged onto the
defaults in `evaluation.py`) and `reference`; `uv run pytest` checks it is valid and the set stays balanced
(≥ 6 per team).

## Status

| Phase | Content | Status |
|---|---|---|
| 1 | SAP: demo program, job monitor → xMatters, runner, TR release | done (alerts received in xMatters; dedup + retry unit-tested) |
| 2 | Slack integration (cards, threads, buttons) | done (Socket Mode locally, HTTP mode on Cloud Run) |
| 3.1–3.2 | Alert pipeline + classification | done; eval 20 cases (2026-12-07): routing 20/20, solution 19–20/20 (target ≥ 90 % / ≥ 80 %), see [Evaluation](#evaluation) |
| 3.3 | Chat agent in Slack threads | done |
| 3.4 | Fix agent with test document | done (live fix in DEV: before dump, after finished) |
| 3.5 | Approval + TR release | done (fix TR released after approval in Slack) |
| – | Deploy to GCP (Terraform + Cloud Run) | done; full end-to-end test SAP → xMatters → Cloud Run → Slack → fix → TR release passed (2026-11-21); pause/resume via `paused` |
| – | Jira ticketing (backend first) | done; end-to-end tests passed locally and on Cloud Run (2026-11-28): ticket per alert, status comments + mapped statuses, PDF attachments, reject, approve, release ([spec](docs/features/ticketing-jira.md)) |
| – | Next | reject should roll back the rejected change in SAP DEV; a way to close alerts (`CLOSED`); ticket-first redesign ([spec](docs/features/ticketing-first.md)) |
| – | Open | SM36 schedule of the job monitor; LangSmith trace check; release-failure path live; ST22 screenshot inside a full fix run |

Details and checklists: [`PLAN.md`](PLAN.md).

## License

MIT, see [`LICENSE`](LICENSE).
