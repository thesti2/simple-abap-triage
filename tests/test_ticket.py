"""Jira ticketing (docs/features/ticketing-jira.md). Offline: FakeTicketClient + httpx MockTransport."""

import asyncio
import json
import os

import httpx
import pytest
from sqlalchemy import create_engine, text

from app.chat.fake import FakeChatClient
from app.chat.slack_blocks import alert_blocks
from app.config import Settings
from app.db import Repository
from app.main import Services, run_pipeline
from app.pipeline.alert_graph import build_alert_graph
from app.ticket.fake import FakeTicketClient
from app.ticket.format import ticket_description, ticket_summary
from app.ticket.jira import JiraError, JiraTicketClient
from app.ticket.sync import TicketSync, parse_status_map, ticket_sync_from_settings
from tests.conftest import load, triaged
from tests.test_fix_worker import FakeAdt, _approved, _fix_script, _worker


@pytest.fixture
def jira() -> FakeTicketClient:
    return FakeTicketClient(transitions={"Resolved", "Closed", "Waiting for approval"})


@pytest.fixture
def sync(repo, jira) -> TicketSync:
    s = TicketSync(jira, parse_status_map("RELEASED=Resolved, CLOSED=Closed, FIX_READY=Waiting for approval"))
    repo.listeners.append(s.on_transition)
    return s


def _services(repo, chat, classifier, tickets) -> Services:
    settings = Settings(_env_file=None, slack_mode="off")
    return Services(settings, repo, classifier, chat, build_alert_graph(repo, classifier, chat, tickets),
                    tickets=tickets)


# ---------------------------------------------------------------- pipeline
def test_pipeline_creates_ticket_before_chat(repo, chat, classifier, jira, sync):
    p = load("div0")
    out = run_pipeline(_services(repo, chat, classifier, sync), p)
    a = repo.get(p["alert_id"])
    assert out["ticket_key"] == "TRI-1" and a.ticket_key == "TRI-1" and out["posted"] is True
    assert jira.created["TRI-1"]["category"] == "DEVELOPER"  # created from the triaged alert
    assert chat.posted[0]["ticket_key"] == "TRI-1"  # the Slack card can link it


def test_new_ticket_gets_status_mapped_for_triaged(repo, chat, classifier):
    jira = FakeTicketClient(transitions={"Pending"})
    tickets = TicketSync(jira, {"TRIAGED": "Pending"})
    repo.listeners.append(tickets.on_transition)
    run_pipeline(_services(repo, chat, classifier, tickets), load("div0"))
    assert jira.moves == [("TRI-1", "Pending")] and jira.comments == []  # moved, but no comment for the creation


def test_ticket_failure_still_posts_to_chat(repo, chat, classifier):
    tickets = TicketSync(FakeTicketClient(fail=True))
    repo.listeners.append(tickets.on_transition)
    p = load("rfc")
    out = run_pipeline(_services(repo, chat, classifier, tickets), p)
    a = repo.get(p["alert_id"])
    assert out["posted"] is True and out["ticket_error"] and a.ticket_key is None and a.status == "TRIAGED"


def test_pipeline_without_ticketing_is_unchanged(services, repo):
    p = load("data")
    out = run_pipeline(services, p)
    assert "ticket_key" not in out and repo.get(p["alert_id"]).ticket_key is None


def test_ticketing_off_when_not_configured(monkeypatch):
    for k in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY", "JIRA_ISSUE_TYPE", "JIRA_STATUS_MAP"):
        monkeypatch.delenv(k, raising=False)  # app.config exports .env into the environment
    assert ticket_sync_from_settings(Settings(_env_file=None)) is None
    on = Settings(_env_file=None, jira_base_url="https://x.example", jira_email="bot@x.example",
                  jira_api_token="t", jira_project_key="TRI", jira_issue_type="Task", jira_status_map="CLOSED=Done")
    s = ticket_sync_from_settings(on)
    assert s is not None and s.status_map == {"CLOSED": "Done"}


# ---------------------------------------------------------------- status sync
def test_status_changes_comment_and_mapped_transition(repo, jira, sync):
    aid = triaged(repo, "div0")
    repo.update_fields(aid, ticket_key="TRI-7")
    repo.transition(aid, "FIX_REQUESTED", actor="slack:U1", note="fix requested for ZTRIAGE_DEMO_BUG/ZBUG_DIV0")
    repo.transition(aid, "CLOSED", actor="slack:U1")
    assert [k for k, _ in jira.comments] == ["TRI-7", "TRI-7"]
    assert "TRIAGED* → *FIX_REQUESTED" in jira.comments[0][1] and "slack:U1" in jira.comments[0][1]
    assert jira.moves == [("TRI-7", "Closed")]  # FIX_REQUESTED is not mapped


def test_no_ticket_key_no_calls(repo, jira, sync):
    aid = triaged(repo, "div0")
    repo.transition(aid, "CLOSED")
    assert jira.comments == [] and jira.moves == []


def test_ticket_error_never_blocks_transition(repo):
    tickets = TicketSync(FakeTicketClient(fail=True), {"CLOSED": "Closed"})
    repo.listeners.append(tickets.on_transition)
    repo.listeners.append(lambda *a: 1 / 0)  # even a broken listener does not undo the change
    aid = triaged(repo, "div0")
    repo.update_fields(aid, ticket_key="TRI-1")
    assert repo.transition(aid, "CLOSED").status == "CLOSED" and repo.get(aid).status == "CLOSED"


def test_parse_status_map():
    assert parse_status_map(" released = Resolved ,bad, =x,CLOSED=") == {"RELEASED": "Resolved"}
    assert parse_status_map("") == {}


# ---------------------------------------------------------------- fix worker
@pytest.fixture
def fix_alert_with_ticket(repo):
    aid = triaged(repo, "div0")
    repo.update_fields(aid, chat_channel="C1", chat_thread="1.1", ticket_key="TRI-3")
    repo.transition(aid, "FIX_REQUESTED", actor="slack:U1")
    return aid


def test_worker_attaches_files_and_rca(repo, chat, jira, sync, fix_alert_with_ticket, tmp_path):
    w = _worker(repo, chat, FakeAdt(), _fix_script(), tmp_path)
    w.tickets = sync
    assert asyncio.run(w.process(fix_alert_with_ticket)) == "FIX_READY"
    assert [k for k, _ in jira.attachments] == ["TRI-3"] * 3
    assert any(n.endswith("_fix_report.pdf") for _, n in jira.attachments)
    assert not any(n.endswith(".html") for _, n in jira.attachments)
    rca = jira.comments[-1][1]
    assert "Fix ready for review" in rca and "XYZK900001" in rca and "P_QTY = 0" in rca
    assert ("TRI-3", "Waiting for approval") in jira.moves


def test_release_ticket_names_only_root_tr(repo, chat, jira, sync, fix_alert_with_ticket, tmp_path):
    _approved(repo, fix_alert_with_ticket)
    w = _worker(repo, chat, FakeAdt(), _fix_script(), tmp_path)
    w.tickets = sync
    assert asyncio.run(w.release(fix_alert_with_ticket)) == "RELEASED"
    released = jira.comments[-1][1]
    assert "*RELEASED*" in released and "XYZK900001" in released and "XYZK900002" not in released
    assert jira.moves[-1] == ("TRI-3", "Resolved")


# ---------------------------------------------------------------- db + card + texts
def test_existing_db_gets_ticket_key_column(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    eng = create_engine(url)
    with eng.begin() as c:  # a table as created before this feature (no ticket_key)
        c.execute(text("CREATE TABLE alerts (alert_id VARCHAR(200) PRIMARY KEY, status VARCHAR(30))"))
    eng.dispose()
    repo = Repository(url)
    cols = [r[1] for r in repo.engine.connect().execute(text("PRAGMA table_info(alerts)"))]
    assert "ticket_key" in cols


def test_card_shows_ticket_link():
    a = {"alert_id": "A1", "status": "TRIAGED", "job_name": "J", "ticket_key": "TRI-5",
         "ticket_url": "https://jira.example/browse/TRI-5"}
    ctx = alert_blocks(a)[-1]["elements"][0]["text"]
    assert "<https://jira.example/browse/TRI-5|TRI-5>" in ctx
    assert "ticket" not in alert_blocks({"alert_id": "A1", "job_name": "J"})[-1]["elements"][0]["text"]


def test_ticket_texts(repo):
    aid = triaged(repo, "div0")
    a = repo.get(aid).to_dict()
    assert ticket_summary(a).startswith("[DEVELOPER] SAP job ZTRIAGE_TEST_DIV0: COMPUTE_INT_ZERODIVIDE")
    d = ticket_description(a)
    assert "h3. Root cause\nrc" in d and "ZTRIAGE_DEMO_BUG / ZBUG_DIV0" in d and "{noformat}" in d
    assert "Job canceled" in d
    assert len(ticket_summary({**a, "runtime_error": "X" * 400})) <= 255


# ---------------------------------------------------------------- Jira REST client (mocked HTTP)
def _jira(handler) -> tuple[JiraTicketClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return handler(req)

    client = JiraTicketClient("https://site.example/", "bot@x.example", "tok", "TRI", "Task",
                              client=httpx.Client(transport=httpx.MockTransport(h)))
    return client, seen


def test_jira_create_comment_transition_attach(tmp_path):
    def handler(req):
        if req.method == "GET" and req.url.path.endswith("/transitions"):
            return httpx.Response(200, json={"transitions": [{"id": "11", "name": "Start", "to": {"name": "In Progress"}},
                                                             {"id": "31", "name": "Resolve", "to": {"name": "Resolved"}}]})
        if req.url.path.endswith("/issue"):
            return httpx.Response(201, json={"key": "TRI-9"})
        return httpx.Response(204 if req.url.path.endswith("/transitions") else 200, json=[])

    c, seen = _jira(handler)
    assert c.create({"alert_id": "A1", "category": "BASIS", "job_name": "J"}) == "TRI-9"
    body = json.loads(seen[0].content)["fields"]
    assert body["project"] == {"key": "TRI"} and body["issuetype"] == {"name": "Task"}
    assert body["labels"] == ["abap-triage", "triage-basis"]
    assert seen[0].url == "https://site.example/rest/api/2/issue" and seen[0].headers["authorization"].startswith("Basic ")

    c.comment("TRI-9", "hello")
    assert json.loads(seen[-1].content) == {"body": "hello"}

    assert c.transition("TRI-9", "resolved") is True  # matches the target status name
    assert json.loads(seen[-1].content) == {"transition": {"id": "31"}}
    assert c.transition("TRI-9", "Closed") is False

    f = tmp_path / "report.html"
    f.write_text("<html/>", encoding="utf-8")
    c.attach("TRI-9", f)
    assert seen[-1].url.path.endswith("/issue/TRI-9/attachments") and seen[-1].headers["x-atlassian-token"] == "no-check"
    assert b'filename="report.html"' in seen[-1].content
    assert c.url("TRI-9") == "https://site.example/browse/TRI-9"


def test_jira_error_is_raised():
    c, _ = _jira(lambda req: httpx.Response(400, json={"errors": {"issuetype": "invalid"}}))
    with pytest.raises(JiraError, match="400"):
        c.create({"alert_id": "A1"})


# ---------------------------------------------------------------- live: uv run pytest -m live tests/test_ticket.py -s
@pytest.mark.live
def test_live_jira_roundtrip(tmp_path):
    os.environ.pop("LANGSMITH_TRACING", None)
    s = ticket_sync_from_settings(Settings())
    if s is None:
        pytest.skip("JIRA_* not set in .env")
    c = s.client
    alert = {**load("div0"), "alert_id": "LIVE-TEST", "category": "DEVELOPER", "summary": "Live test - safe to close",
             "root_cause": "test", "recommendation": "close this ticket", "payload": load("div0")}
    key = c.create(alert)
    c.comment(key, "Live test comment from the ABAP triage backend.")
    f = tmp_path / "live_test.txt"
    f.write_text("attachment test", encoding="utf-8")
    c.attach(key, f)
    moved = {name: c.transition(key, name) for name in s.status_map.values()}
    print(f"created {c.url(key)}; transitions tried: {moved}")
