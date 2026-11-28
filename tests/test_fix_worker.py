import asyncio
import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.fix.evidence import TEST_INCLUDE, parse_unit_output, render_test_include
from app.fix.fix_agent import FixSession, build_fix_tools
from app.fix.report import FixReport
from app.fix.worker import FixWorker
from tests.conftest import triaged

BUGGY = "REPORT ztriage_demo_bug.\n  lv_unit_price = p_total / p_qty.\n"
FIXED = "REPORT ztriage_demo_bug.\n  IF p_qty = 0. MESSAGE 'Quantity 0' TYPE 'S'. RETURN. ENDIF.\n  lv_unit_price = p_total / p_qty.\n"


def _unit_output(status: str, runtime_error: str = "") -> str:
    data = {"jobname": "ZTRIAGE_RUN_ZTRIAGE_DEMO_BUG", "jobcount": "1", "status": status,
            "joblog": ["Job started", "Job canceled" if status == "A" else "Job finished"],
            "spool": [] if status == "A" else ["Unit price : 100"],
            "dump": {"runtime_error": runtime_error, "program": "ZTRIAGE_DEMO_BUG", "line": "55" if runtime_error else ""},
            "summary": f"status {status}"}
    return ("[FAILURE] zcl_triage_evidence\n  Critical Assertion Error: 'TRIAGE_EVIDENCE'\n  Details:\n    '@@EVIDENCE@@"
            + json.dumps(data) + "@@END@@'\n")


class FakeAdt:
    """Simulates the SAP side: a program whose job dumps while the bug is in the source."""

    def __init__(self, source: str = BUGGY, locked_tr: str | None = "XYZK900001", fix_works: bool = True):
        self.source, self.inactive = source, source
        self.locked_tr, self.fix_works = locked_tr, fix_works
        self.test_include = ""
        self.edits: list[tuple] = []
        self.created_tr = None

    async def read_file(self, aff):
        assert aff == TEST_INCLUDE
        return self.test_include

    async def write_file(self, aff, old, new, transport=""):
        assert old == self.test_include
        self.test_include = new
        return "Edit successful."

    async def activate(self, name, obj_type="PROG"):
        if obj_type == "PROG":
            self.source = self.inactive
        return "Activation successful"

    release_ok = True

    async def run_unit_tests(self, name, obj_type="CLAS"):
        if "Z_TRIAGE_TR_RELEASE" in self.test_include:
            data = ({"released": "X", "status": "R", "messages": ["S: XYZK900002 released", "S: XYZK900001 released"]}
                    if self.release_ok else
                    {"released": "", "status": "D", "messages": ["S: XYZK900002 released",
                                                                 "E: Release of XYZK900001 failed (rc 8): object locked"]})
            return "Critical Assertion Error: 'TRIAGE_RELEASE' Details: '@@EVIDENCE@@" + json.dumps(data) + "@@END@@'"
        buggy = "p_total / p_qty" in self.source and ("IF p_qty = 0" not in self.source or not self.fix_works)
        return _unit_output("A", "COMPUTE_INT_ZERODIVIDE") if buggy else _unit_output("F")

    async def transports_for(self, name, obj_type="PROG"):
        if self.locked_tr:
            return True, [{"transportRequestNumber": self.locked_tr}]
        return True, [{"transportRequestNumber": "XYZK1"}, {"transportRequestNumber": "XYZK2"}]

    async def create_transport(self, name, description, obj_type="PROG"):
        self.created_tr = "XYZK900099"
        return self.created_tr

    async def read_source(self, name, obj_type="PROG"):
        return self.inactive

    async def edit_source(self, name, old, new, transport, obj_type="PROG"):
        if old not in self.inactive:
            return "Error: old string not found"
        self.inactive = self.inactive.replace(old, new, 1)
        self.edits.append((name, transport))
        return "Edit successful."

    async def check(self, name, obj_type="PROG"):
        return "Check successful"

    async def atc(self, name, obj_type="PROG"):
        return {"summaryInformation": "0 findings"}


class ScriptedModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        class _S:
            def invoke(self, *a, **k):
                return FixReport(root_cause="P_QTY = 0 divides by zero at line 55.", change_summary="Added a zero check.",
                                 test_summary="Before: dump. After: finished.", risk_notes="Check message text.")
        return _S()


def _fix_script(edit_old="  lv_unit_price = p_total / p_qty.\n", activate=True):
    msgs = [
        AIMessage(content="", tool_calls=[{"name": "read_source", "args": {"object_name": "ZTRIAGE_DEMO_BUG"}, "id": "1"}]),
        AIMessage(content="", tool_calls=[{"name": "edit_source", "id": "2", "args": {
            "object_name": "ZTRIAGE_DEMO_BUG", "old_string": edit_old,
            "new_string": "  IF p_qty = 0. MESSAGE 'Quantity 0' TYPE 'S'. RETURN. ENDIF.\n" + edit_old}}]),
        AIMessage(content="", tool_calls=[{"name": "check_syntax", "args": {"object_name": "ZTRIAGE_DEMO_BUG"}, "id": "3"}]),
    ]
    if activate:
        msgs.append(AIMessage(content="", tool_calls=[{"name": "activate", "args": {"object_name": "ZTRIAGE_DEMO_BUG"}, "id": "4"}]))
    msgs.append(AIMessage(content="Added a zero check for P_QTY before the division."))
    return ScriptedModel(messages=iter(msgs))


@pytest.fixture
def fix_alert(repo):
    aid = triaged(repo, "div0")
    repo.update_fields(aid, chat_channel="C1", chat_thread="1.1")
    repo.transition(aid, "FIX_REQUESTED", actor="slack:U1")
    return aid


async def fake_pdf(html_path, pdf_path):
    """Stands in for Chromium in unit tests (real printing: test_html_to_pdf_real)."""
    pdf_path.write_bytes(b"%PDF-1.7 fake")
    return pdf_path


def _worker(repo, chat, adt, model, tmp_path, max_attempts=1, pdf_renderer=fake_pdf):
    return FixWorker(repo, adt, model, chat, report_dir=tmp_path / "reports", abap_copy_dir=None,
                     activation_wait_s=0, stale_retries=1, max_attempts=max_attempts, pdf_renderer=pdf_renderer)


# ---------------------------------------------------------------- evidence
def test_test_include_template_and_injection_guard():
    src = render_test_include("ztriage_demo_bug", "zbug_div0")
    assert "iv_program = 'ZTRIAGE_DEMO_BUG' iv_variant = 'ZBUG_DIV0'" in src and "@@EVIDENCE@@" in src
    with pytest.raises(ValueError):
        render_test_include("ZX' ). DELETE FROM mara. ( '", "V")


def test_parse_unit_output():
    ev = parse_unit_output("P", "V", _unit_output("A", "COMPUTE_INT_ZERODIVIDE"))
    assert ev.status == "A" and not ev.ok and ev.dump["runtime_error"] == "COMPUTE_INT_ZERODIVIDE"
    with pytest.raises(ValueError):
        parse_unit_output("P", "V", "Overall Test Run Status: [PASSED]")


# ---------------------------------------------------------------- guardrails
def _tools(adt, **kw):
    s = FixSession(allowed={"ZTRIAGE_DEMO_BUG"}, transport="XYZK900001", **kw)
    return s, {t.name: t for t in build_fix_tools(adt, s)}


def test_guard_refuses_other_objects():
    adt = FakeAdt()
    s, t = _tools(adt)
    out = asyncio.run(t["edit_source"].ainvoke({"object_name": "SAPMV45A", "old_string": "a", "new_string": "b"}))
    assert out.startswith("REFUSED") and adt.edits == []


def test_activate_requires_clean_check_and_edits_use_worker_transport():
    adt = FakeAdt()
    s, t = _tools(adt)
    asyncio.run(t["edit_source"].ainvoke({"object_name": "ztriage_demo_bug", "old_string": "p_total / p_qty",
                                          "new_string": "p_total / 1"}))
    assert adt.edits == [("ZTRIAGE_DEMO_BUG", "XYZK900001")]
    assert asyncio.run(t["activate"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG"})).startswith("REFUSED")
    asyncio.run(t["check_syntax"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG"}))
    assert "successful" in asyncio.run(t["activate"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG"}))


def test_tool_errors_go_back_to_the_agent():
    from app.fix.adt import AdtError

    class _Failing(FakeAdt):
        async def edit_source(self, *a, **k):
            raise AdtError("[OLD_STRING_NOT_FOUND] 'oldString' was not found")

    s, t = _tools(_Failing())
    out = asyncio.run(t["edit_source"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG", "old_string": "x", "new_string": "y"}))
    assert out.startswith("ERROR") and "Re-read" in out and s.edits == []


def test_read_source_marks_line_numbers():
    s, t = _tools(FakeAdt())
    assert "   2| " in asyncio.run(t["read_source"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG"}))


def test_retry_reuses_previous_fix_transport(repo, chat, tmp_path):
    adt = FakeAdt(locked_tr=None)
    w = _worker(repo, chat, adt, _fix_script(), tmp_path)
    assert asyncio.run(w.choose_transport("ZTRIAGE_DEMO_BUG", "A1", previous="XYZK2")) == "XYZK2"
    assert adt.created_tr is None


def test_edit_limit():
    adt = FakeAdt()
    s, t = _tools(adt, max_edits=1)
    asyncio.run(t["edit_source"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG", "old_string": "REPORT", "new_string": "REPORT"}))
    out = asyncio.run(t["edit_source"].ainvoke({"object_name": "ZTRIAGE_DEMO_BUG", "old_string": "x", "new_string": "y"}))
    assert "limit" in out


# ---------------------------------------------------------------- worker flow
def test_worker_happy_path(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt()
    status = asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).process(fix_alert))
    assert status == "FIX_READY"
    a = repo.get(fix_alert)
    assert a.status == "FIX_READY" and a.fix_tr == "XYZK900001"          # object was locked -> that TR
    assert [t for _, t in chat.files] == ["Before fix", "After fix", "Fix test document"]
    assert str(chat.uploaded["Fix test document"]).endswith("_fix_report.pdf")  # the PDF is shared, not the HTML
    assert "Fix ready for review" in chat.replies[-1][1]
    html = next((tmp_path / "reports").glob("*_fix_report.html")).read_text(encoding="utf-8")
    assert "PASSED: before = CANCELLED, after = FINISHED" in html and "+  IF p_qty = 0" in html
    assert [e.to_status for e in repo.history(fix_alert)][-2:] == ["FIX_IN_PROGRESS", "FIX_READY"]


def test_pdf_failure_shares_html(repo, chat, fix_alert, tmp_path):
    async def broken(html_path, pdf_path):
        raise RuntimeError("chromium not installed")

    assert asyncio.run(_worker(repo, chat, FakeAdt(), _fix_script(), tmp_path, pdf_renderer=broken)
                       .process(fix_alert)) == "FIX_READY"
    assert str(chat.uploaded["Fix test document"]).endswith("_fix_report.html")


def test_html_to_pdf_real(tmp_path):
    """Prints a real PDF with Chromium (skipped where Playwright's browser is not installed)."""
    from app.fix.report import html_to_pdf

    src = tmp_path / "r.html"
    src.write_text("<html><body><h1>Fix test document</h1><pre>" + "x" * 400 + "</pre></body></html>",
                   encoding="utf-8")
    try:
        out = asyncio.run(html_to_pdf(src, tmp_path / "r.pdf"))
    except Exception as e:  # noqa: BLE001
        if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
            pytest.skip("Playwright Chromium not installed")
        raise
    data = out.read_bytes()
    assert data.startswith(b"%PDF-") and len(data) > 1000


class _FakeScreens:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def capture_dump(self, program, runtime_error, path):
        return await self.capture_run(program, f"dump:{runtime_error}", path)

    async def capture_run(self, program, variant, path):
        self.calls.append((program, variant, path.name))
        if self.fail:
            raise RuntimeError("WebGUI logon failed")
        path.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        Image.new("RGB", (20, 10), "white").save(path)
        return path


def test_worker_uses_real_sap_screenshots(repo, chat, fix_alert, tmp_path):
    screens = _FakeScreens()
    w = _worker(repo, chat, FakeAdt(), _fix_script(), tmp_path)
    w.screens = screens
    assert asyncio.run(w.process(fix_alert)) == "FIX_READY"
    # before: the dump from ST22 (WebGUI shows no dump screen); after: the foreground run of the variant
    assert [(p, v) for p, v, _ in screens.calls] == [("ZTRIAGE_DEMO_BUG", "dump:COMPUTE_INT_ZERODIVIDE"),
                                                     ("ZTRIAGE_DEMO_BUG", "ZBUG_DIV0")]
    uploaded = chat.uploaded
    assert str(uploaded["Before fix"]).endswith("_before_sap.png") and str(uploaded["After fix"]).endswith("_after_sap.png")
    html = next((tmp_path / "reports").glob("*_fix_report.html")).read_text(encoding="utf-8")
    assert html.count("data:image/png;base64,") == 2 and "Background job result" in html


def test_screenshot_failure_falls_back_to_text_images(repo, chat, fix_alert, tmp_path):
    w = _worker(repo, chat, FakeAdt(), _fix_script(), tmp_path)
    w.screens = _FakeScreens(fail=True)
    assert asyncio.run(w.process(fix_alert)) == "FIX_READY"
    uploaded = chat.uploaded
    assert str(uploaded["Before fix"]).endswith("_before.png")
    assert "data:image/png" not in next((tmp_path / "reports").glob("*_fix_report.html")).read_text(encoding="utf-8")


def test_webgui_config_urls(monkeypatch):
    from app.fix.webgui import WebGuiConfig

    monkeypatch.delenv("SAP_WEBGUI_PASSWORD", raising=False)
    assert WebGuiConfig.from_env() is None
    cfg = WebGuiConfig("https://sap.example:44300/sap/bc/gui/sap/its/webgui?sap-client=100", "U", "P", "EN")
    url = cfg.start_url("SA38 RS38M-PROGRAMM=ZX")
    assert url.startswith("https://sap.example:44300/sap/bc/gui/sap/its/webgui?") and "sap-client=100" in url
    assert "sap-language=EN" in url and "~transaction=SA38%20RS38M-PROGRAMM%3DZX" in url and "saml2=disabled" in url
    assert cfg.logoff_url() == "https://sap.example:44300/sap/public/bc/icf/logoff"


def test_worker_creates_transport_when_not_locked(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt(locked_tr=None)
    asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).process(fix_alert))
    assert repo.get(fix_alert).fix_tr == "XYZK900099" and adt.edits[0][1] == "XYZK900099"


def test_worker_cannot_reproduce(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt(source=FIXED)
    status = asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).process(fix_alert))
    assert status == "FIX_FAILED" and "could not reproduce" in chat.replies[-1][1] and adt.edits == []


def test_worker_agent_did_not_activate(repo, chat, fix_alert, tmp_path):
    status = asyncio.run(_worker(repo, chat, FakeAdt(), _fix_script(activate=False), tmp_path).process(fix_alert))
    assert status == "FIX_FAILED" and "did not produce an activated change" in chat.replies[-1][1]


def test_worker_fix_does_not_help(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt(fix_works=False)
    status = asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).process(fix_alert))
    assert status == "FIX_FAILED" and "still ends CANCELLED" in chat.replies[-1][1]
    assert len(chat.files) == 3  # report is still uploaded for the developer


def test_stale_program_load_is_retried(repo, chat, fix_alert, tmp_path):
    class _Stale(FakeAdt):
        """First after-run still uses the old program load (same dump), second one the new code."""
        def __init__(self):
            super().__init__()
            self.after_runs = 0

        async def run_unit_tests(self, name, obj_type="CLAS"):
            if "IF p_qty = 0" in self.source:
                self.after_runs += 1
                if self.after_runs == 1:
                    return _unit_output("A", "COMPUTE_INT_ZERODIVIDE")
            return await super().run_unit_tests(name, obj_type)

    adt = _Stale()
    assert asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).process(fix_alert)) == "FIX_READY"
    assert adt.after_runs == 2


def test_second_attempt_gets_after_result(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt(fix_works=False)
    first = _fix_script().messages
    second = _fix_script().messages
    model = ScriptedModel(messages=iter(list(first) + list(second)))
    status = asyncio.run(_worker(repo, chat, adt, model, tmp_path, max_attempts=2).process(fix_alert))
    assert status == "FIX_FAILED"
    assert any("Attempt 1" in text for _, text in chat.replies)


# ---------------------------------------------------------------- 3.5 release
def _approved(repo, aid, tr="XYZK900001"):
    for s in ("FIX_IN_PROGRESS", "FIX_READY"):
        repo.transition(aid, s)
    repo.transition(aid, "APPROVED", actor="slack:U9", approved_by="U9", fix_tr=tr)


def test_release_after_approval(repo, chat, fix_alert, tmp_path):
    _approved(repo, fix_alert)
    adt = FakeAdt()
    w = _worker(repo, chat, adt, _fix_script(), tmp_path)
    w.uat_sid = "UAT"
    assert asyncio.run(w.release(fix_alert)) == "RELEASED"
    assert "iv_trkorr   = 'XYZK900001'" in adt.test_include
    assert repo.get(fix_alert).status == "RELEASED"
    assert "released (approved by <@U9>) - ready for import to UAT" in chat.replies[-1][1]
    assert "XYZK900002" not in chat.replies[-1][1]  # AGENTS.md: only the root TR in the chat, not its tasks


def test_release_failure_keeps_approved(repo, chat, fix_alert, tmp_path):
    _approved(repo, fix_alert)
    adt = FakeAdt()
    adt.release_ok = False
    assert asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).release(fix_alert)) == "APPROVED"
    assert "was not released" in chat.replies[-1][1] and "object locked" in chat.replies[-1][1]
    assert "XYZK900002" not in chat.replies[-1][1]


def test_release_only_when_approved(repo, chat, fix_alert, tmp_path):
    adt = FakeAdt()
    assert asyncio.run(_worker(repo, chat, adt, _fix_script(), tmp_path).release(fix_alert)) == "FIX_REQUESTED"
    assert adt.test_include == ""  # nothing was prepared / released


def test_release_template_rejects_bad_tr():
    from app.fix.evidence import render_release_include

    with pytest.raises(ValueError):
        render_release_include("XYZK90' ). DELETE")


def test_worker_refuses_standard_program(repo, chat, fix_alert, tmp_path):
    repo.update_fields(fix_alert, program="SAPMV45A")
    status = asyncio.run(_worker(repo, chat, FakeAdt(), _fix_script(), tmp_path).process(fix_alert))
    assert status == "FIX_FAILED" and "not a custom" in chat.replies[-1][1]


# ---------------------------------------------------------------- repo copy without private system ids
def test_mask_system_ids():
    from app.fix.worker import mask_system_ids

    src = '" Triage alert ABC-300-ZJOB-123: fix\n" see ABC-200-ZJOB-9 too\nDATA abc TYPE i. " ABC-DEF stays\n'
    out = mask_system_ids(src, "ABC", "300")
    assert "XYZ-100-ZJOB-123" in out and "XYZ-200-ZJOB-9" in out and "ABC-DEF stays" in out and "ABC-" not in out.split("ABC-DEF")[0]
    assert mask_system_ids(src, "", "") == src


def test_worker_copy_masks_real_system(repo, chat, fix_alert, tmp_path):
    copy_dir = tmp_path / "ABAP"
    copy_dir.mkdir()
    (copy_dir / "ztriage_demo_bug.prog.abap").write_text("old\n", encoding="utf-8")
    p = repo.get(fix_alert).payload | {"system": "ABC", "client": "300"}
    repo.update_fields(fix_alert, payload=p, system="ABC")
    script = _fix_script()
    adt = FakeAdt()
    w = FixWorker(repo, adt, script, chat, report_dir=tmp_path / "reports", abap_copy_dir=copy_dir,
                  activation_wait_s=0, stale_retries=1, max_attempts=1)
    original_read = adt.read_source

    async def read_with_comment(name):
        return (await original_read(name)).replace("  lv_unit_price", f'  " Triage alert ABC-300-JOB-1: fix\n  lv_unit_price', 1)
    adt.read_source = read_with_comment
    assert asyncio.run(w.process(fix_alert)) == "FIX_READY"
    copied = (copy_dir / "ztriage_demo_bug.prog.abap").read_text(encoding="utf-8")
    assert "XYZ-100-JOB-1" in copied and "ABC-300" not in copied
