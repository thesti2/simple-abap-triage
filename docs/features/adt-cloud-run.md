# Feature: ADT from Cloud Run via BTP Integration Suite, with principal propagation

- **Status:** draft
- **Owner:** <TEAM>
- **Related:** `PLAN.md` § 6 Risk 3 (network GCP → SAP DEV), `TBD.md` items 2 and 3, [`mvp-triage.md`](mvp-triage.md) (fix
  sub-agent), `app/fix/adt.py`

## Goal
Today the fix worker reaches SAP DEV only through the Eclipse ADT MCP server on one workstation, and every SAP write
runs as that single user. This feature makes three changes:
- ADT is exposed as an MCP server through **SAP BTP Integration Suite** (MCP Gateway) and **Cloud Connector**, so no
  Eclipse is needed.
- The fix worker runs on **Cloud Run**.
- SAP writes run under the identity of the **person who requested or approved them** (principal propagation).

## Flow
1. **Slack:** a developer clicks *Fix it*. The alert moves to `FIX_REQUESTED`, with the requester recorded as the
   transition actor (`app/actions.py`).
2. **Cloud Run worker** (Cloud Run job or service, replacing the local poller) picks up the alert.
3. **Identity:** the worker maps the requester's Slack user to the corporate identity (Slack profile email → IdP
   user). It obtains a user access token for that identity from SAP Cloud Identity Services (IAS); see
   *Token options*.
4. **MCP call:** the worker calls the Integration Suite MCP Gateway (streamable HTTP,
   `Authorization: Bearer <user token>`).
5. **Integration Suite:** API Management checks the token and routes each tool to an iFlow. The iFlow calls ADT REST
   on SAP DEV through **Cloud Connector with principal propagation**: Cloud Connector issues a short-lived X.509
   certificate for the user, and SAP DEV maps it to the SAP user (certificate rule, transaction CERTRULE).
6. **Who does what in SAP:**
   - Source edit, syntax check, activation, TR create, reproduce runs, ATC → run as the **requester**.
   - TR release → runs as the **approver** (`approved_by`), after the approval rules in code pass (rule 6).
7. **Failure:** if a user has no consent, no SAP mapping or no authorisation, the step fails and Slack / Jira show
   a clear message (e.g. "<user> has no SAP developer authorisation in DEV"). There is **no fallback to a
   technical user for writes**.

## Requirements
- **Same tool surface as today.** The MCP tools are stateless and named by us. They match the 9 tools `AdtGateway`
  uses now:

  | MCP tool | ADT REST behind it (iFlow) |
  |---|---|
  | `read_source` | GET source of program / class include |
  | `edit_source` | CSRF token + lock → PUT source (lock handle, TR) → unlock, **in one iFlow exchange** |
  | `check` | syntax check run |
  | `activate` | activation |
  | `transport_lookup`, `transport_create` | CTS transport checks / create request |
  | `run_unit_tests` | ABAP Unit run (reproduce runs, see `app/fix/evidence.py`) |
  | `atc_start`, `atc_result` | ATC run + poll |
  | `release_transport` | TR release (today via ABAP Unit helper, `app/fix/release.py`) |

- `AdtGateway` (`app/fix/adt.py`) stays the **only** place that talks to SAP. The fix agent and the worker flow do
  not change.
- **DEV only:** Cloud Connector exposes only DEV, and only the ADT path (`/sap/bc/adt/`). UAT / PRD are not
  reachable.
- **Authorisations:** requesters need SAP developer authorisation in DEV (S_DEVELOP, developer key where required).
  Approvers need TR release authorisation. The *Fix it* / *Approve* buttons check the mapping first and explain
  when it is missing.
- **Audit:** every ADT call logs Slack user, IdP user, SAP user, tool and alert id (worker log, IS message
  monitoring). The status notes in Slack / Jira name the SAP user who changed or released.
- **Fallback during rollout:** `SAP_ADT_MODE=eclipse|btp`. The local Eclipse path keeps working until the BTP path
  passes the live test.
- **Screenshots:** the WebGUI before/after screenshots (`app/fix/webgui.py`) need on-prem HTTP. On Cloud Run, either
  route WebGUI through Cloud Connector as the same user, or use the existing text renderer (decide in the spike).
- No private information in committed files: `<BTP_SUBACCOUNT>`, `<IS_HOST>`, `<CC_LOCATION_ID>`, `<IAS_TENANT>`.

### Token options (decision needed)
| | a) User-consented delegation (**recommended**) | b) Trusted assertion (SAML / JWT bearer) |
|---|---|---|
| How | Each developer signs in to IAS once via a Slack link (OAuth authorization code). The backend stores the refresh token encrypted and gets an access token per action | The backend signs an assertion "act as user X" that IAS trusts, for any mapped user |
| User step | One-time sign-in, renewed when the refresh token expires | None |
| Risk | The backend can act only for users who consented; consent can be revoked | The backend can impersonate **any** mapped user; a compromised backend means a compromised identity |
| Security review | Easier to justify | Needs strict limits (allowed users, scopes, short lifetime) |

## Out of scope
- **Third-party ADT MCP servers** (e.g. open-source ADT MCP projects on GitHub). They would bring third-party code
  with write access to SAP, needing AI CoE + Cybersecurity approval (AUP 12.1.b / 12.6.b), and their licences are
  unverified.
- UAT / PRD access, Google Chat, chat agent changes.
- A custom ABAP REST service instead of iFlows. Kept as a fallback idea if stateful ADT editing inside an iFlow
  proves too brittle; that would add ABAP objects (→ `ABAP/`).

## Design notes
- **GCP (Terraform, rule 3):** a Cloud Run job or service for the worker; secrets for the IS OAuth client, the IAS
  client and the token encryption key; no VPC needed (the Integration Suite endpoint is public HTTPS).
- **BTP:**
  - Integration Suite: API Management + MCP Server artifact + Cloud Integration iFlows.
  - IAS with trust to the corporate IdP.
  - Cloud Connector principal propagation (Cloud Connector CA, subject pattern).
  - Configured in the BTP cockpit, or with the SAP BTP Terraform provider if adopted. Either way, record it as an
    exception in `PLAN.md` § Decisions.
- **SAP DEV:** STRUST trust for the Cloud Connector CA; CERTRULE mapping; ICM parameters for certificate forwarding.
  No new ABAP objects expected.
- **Code (after the spike):**
  - `app/fix/adt.py`: tool names, bearer token per call (user-specific).
  - `app/fix/worker.py`: Cloud Run entry point; identity lookup for requester / approver.
  - `app/config.py`: `SAP_ADT_MODE`, IS / IAS settings.
  - Slack: consent link and callback handler.
  - Unit tests with a fake gateway.
- **To verify, not assumed:**
  - Our Integration Suite plan includes the MCP Server artifact. An SAP tutorial lists only the Enhanced, Premium,
    Trial and Free Tier plans.
  - Cookie / CSRF / lock handling across several HTTP calls inside one iFlow exchange.
  - The MCP Gateway passes the user identity through to Cloud Connector principal propagation.
  - Latency of `run_unit_tests` (reproduce runs) through Integration Suite.

## Open questions
- [ ] Token option a) or b)?
- [ ] Does our Integration Suite service plan include the MCP Server artifact?
- [ ] Approvals: Cybersecurity / AI CoE sign-off for an MCP endpoint with write access to SAP DEV (AUP 12.6.b), even
      though it is SAP-hosted.
- [ ] Requester without SAP developer authorisation: hide / block *Fix it*, or restrict it to a developer group?
- [ ] Should reproduce runs also run as the requester (needs batch authorisation), or under a read-only technical user?
- [ ] BTP configuration via cockpit or the SAP BTP Terraform provider?
- [ ] WebGUI screenshots on Cloud Run: through Cloud Connector, or text renderer only?

## Success checklist
**Spike (go / no-go)**
- [ ] Integration Suite plan confirmed; Cloud Connector exposes only DEV `/sap/bc/adt/` – manual check
- [ ] `read_source` end to end (worker → MCP Gateway → iFlow → Cloud Connector → DEV) – `scripts/smoke_adt_mcp.py`
- [ ] `edit_source` with lock / unlock in one exchange works and leaves no lock behind – manual check in SAP (SM12)
- [ ] Principal propagation: the object's "last changed by" is the requester's SAP user – manual check in SAP
- [ ] `run_unit_tests` latency acceptable for reproduce runs – measured

**Build**
- [ ] `SAP_ADT_MODE=btp` in `adt.py`, `eclipse` still works – unit tests with a fake gateway
- [ ] Consent flow (if option a): sign-in link, token stored encrypted, revoke – unit tests + manual
- [ ] Worker on Cloud Run via Terraform – `terraform plan` clean, worker picks up `FIX_REQUESTED`
- [ ] Missing mapping / authorisation → clear message in Slack, no technical-user fallback – unit test
- [ ] Audit log line per ADT call with Slack / IdP / SAP user – unit test

**Live**
- [ ] Full fix from Slack on Cloud Run: object changed by and TR owned by the requester, TR released by the
      approver – manual check in SAP (SE09 / object history)
- [ ] Unit tests added and `uv run pytest` passes
- [ ] Docs updated (README, runbook, PLAN.md Risk 3 + Decisions, Terraform README)
- [ ] No private information in committed files
