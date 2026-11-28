# Jira setup (ticketing)

Works on the **free Jira Service Management plan** (up to 3 agents). Takes about 15 minutes. Feature
description: [`features/ticketing-jira.md`](features/ticketing-jira.md).

All values below go into the git-ignored `.env` only (on GCP: `terraform.tfvars` + Secret Manager), never into
markdown or committed files.

| `.env` key | What it is | Step |
|---|---|---|
| `JIRA_BASE_URL` | Your Jira site, `https://<site>.atlassian.net` | 1 |
| `JIRA_PROJECT_KEY` | Short key of the service project, e.g. `TRI` | 2 |
| `JIRA_EMAIL` | Email of the account the backend acts as | 3 |
| `JIRA_API_TOKEN` | API token of that account | 4 |
| `JIRA_ISSUE_TYPE` | Name of the ticket type to create, e.g. `[System] Incident` | 5 |
| `JIRA_STATUS_MAP` | Optional: alert status → Jira transition / status | 6 |

## 1. Create the Jira site → `JIRA_BASE_URL`
1. Open https://www.atlassian.com/software/jira/service-management/pricing and choose **Free** → **Get it free**.
2. Sign in or sign up with an Atlassian account, and choose a **site name**. This becomes `<site>.atlassian.net`.
3. When the site is ready, copy the address from the browser up to and including `.atlassian.net`, without a
   trailing `/`:
   ```env
   JIRA_BASE_URL=https://<site>.atlassian.net
   ```
   If you already have a Jira Cloud site, use that address and add Jira Service Management to it
   (*Settings ⚙ → Products*).

## 2. Create the service project → `JIRA_PROJECT_KEY`
1. In Jira: **Projects → Create project**.
2. Template: **IT service management** (or **General service management**) → *Use template*.
3. Name it, e.g. `ABAP Triage`. Jira suggests a **Key** under the name field (e.g. `AT`). Change it if you like,
   then click **Create**.
4. The key is the prefix of every ticket number (`AT-1`, `AT-2`, …). You can also find it in
   *Project settings → Details → Key*.
   ```env
   JIRA_PROJECT_KEY=AT
   ```

## 3. Choose the account the backend acts as → `JIRA_EMAIL`
Tickets, comments and status changes appear under this account's name.
- **Recommended:** a dedicated bot account, e.g. `abap-triage-bot@<your-domain>`. Then the history clearly shows
  what the AI did. Invite it: *Settings ⚙ → User management → Invite users*, and give it access to Jira Service
  Management. In the project: *Project settings → People → Add people* with role **Service Desk Team**, so the
  account is an *agent*.
- **Quick start:** use your own account (you're already an agent and admin).

The Free plan has **3 agents**, and a bot account uses one of them.
```env
JIRA_EMAIL=abap-triage-bot@<your-domain>
```

## 4. Create the API token → `JIRA_API_TOKEN`
Sign in to Atlassian **as the account from step 3**, then:
1. Open https://id.atlassian.com/manage-profile/security/api-tokens.
2. **Create API token** (the plain one, not "with scopes"). Name it e.g. `abap-triage backend`, choose an
   **expiry date** (Atlassian allows at most one year), then **Create**.
3. **Copy** the token now. It is shown only once.
   ```env
   JIRA_API_TOKEN=<token>
   ```
4. Put a reminder in your calendar before the expiry date. After it expires, ticketing stops (triage keeps working)
   until you create a new token and update `.env` / Secret Manager.

Check that the email + token work (replace the placeholders; prints your account's display name):
```bash
curl -s -u "<JIRA_EMAIL>:<JIRA_API_TOKEN>" "<JIRA_BASE_URL>/rest/api/2/myself" | grep -o '"displayName":"[^"]*"'
```

## 5. Find the ticket type → `JIRA_ISSUE_TYPE`
1. In the project: *Project settings → Work types* (older sites: *Issue types*). The list shows the available
   types, e.g. `[System] Incident`, `[System] Service request`, `Task`.
2. Copy the name **exactly**, including brackets and spaces. `[System] Incident` fits SAP alerts best.
   ```env
   JIRA_ISSUE_TYPE=[System] Incident
   ```
   Or ask the API for the names (the project key from step 2):
   ```bash
   curl -s -u "<JIRA_EMAIL>:<JIRA_API_TOKEN>" "<JIRA_BASE_URL>/rest/api/2/project/<JIRA_PROJECT_KEY>" \
     | grep -o '"issueTypes":\[.*\]' | grep -o '"name":"[^"]*"'
   ```

## 6. Optional: map alert statuses to Jira → `JIRA_STATUS_MAP`
Without this, every alert status change is only added as a comment. With it, chosen statuses also move the ticket.
1. Create a test ticket in the project (*Create* → the type from step 5), open it and click the **status button**
   (top right, e.g. *Open*). The menu lists the transitions you can take from there, e.g. *In progress*,
   *Resolve*, *Close*. Click through the statuses once to see the names along the workflow.
   Or ask the API (transitions available from the ticket's current status):
   ```bash
   curl -s -u "<JIRA_EMAIL>:<JIRA_API_TOKEN>" "<JIRA_BASE_URL>/rest/api/2/issue/<TICKET>/transitions" \
     | grep -o '"name":"[^"]*"'
   ```
2. Write `ALERT_STATUS=Jira name` pairs, comma separated. A name can be the **transition** name or the **target
   status** name; case doesn't matter. Alert statuses: `TRIAGED`, `FIX_REQUESTED`, `FIX_IN_PROGRESS`, `FIX_READY`,
   `FIX_FAILED`, `APPROVED`, `REJECTED`, `RELEASED`, `CLOSED`.
   ```env
   JIRA_STATUS_MAP=FIX_IN_PROGRESS=In progress,RELEASED=Resolved,CLOSED=Closed
   ```
   A transition only works if it's available from the ticket's current Jira status. If it isn't, the backend
   logs a warning and only adds the comment. Map statuses in workflow order.
3. Delete the test ticket.

## 7. Test
```bash
uv run pytest -m live tests/test_ticket.py -s
```
Creates a throwaway ticket (`Live test - safe to close`), adds a comment and an attachment, tries the mapped
transitions and prints the ticket link. Then send a real test alert:
```bash
uv run python scripts/send_alert.py div0 --new-id
```
The Slack card should show `ticket <KEY>-<n>` with a link.

## 8. GCP (Cloud Run)
Put the non-secret values in `infra/terraform/terraform.tfvars` (`jira_base_url`, `jira_email`, `jira_project_key`,
`jira_issue_type`, `jira_status_map`), run `terraform apply`, then add the token to Secret Manager. See
[`infra/terraform/README.md`](../infra/terraform/README.md) step 4.

## Troubleshooting
| Symptom (backend log) | Cause / fix |
|---|---|
| `Jira POST /issue -> 401` | Wrong email or token, or the token expired. Repeat step 4. |
| `Jira POST /issue -> 400 … issuetype` | `JIRA_ISSUE_TYPE` doesn't match a type of the project exactly (step 5). |
| `Jira POST /issue -> 400 … project` / `404` | Wrong `JIRA_PROJECT_KEY`, or the account has no access to the project. |
| `Jira POST /issue -> 403` | The account is not an agent of the project (step 3). |
| `no transition '…' available` | That transition isn't possible from the ticket's current status (step 6). |
| `… /attachments -> 403` | Attachments are disabled: *Settings ⚙ → System → Attachments* → enable. |
| `Jira not configured - ticketing off` at startup | One of the five required keys is empty (steps 1–5). The fix worker logs `Jira ticketing: off`. |
