"""Ticket texts (pure functions, Jira wiki markup for REST API v2 - unit tested)."""

from __future__ import annotations

from typing import Any

SUMMARY_LIMIT = 250  # Jira summary max is 255
TEXT_LIMIT = 30000  # Jira text fields max is 32767 characters

_CATEGORY = {
    "DEVELOPER": "Developer (program bug)",
    "FUNCTIONAL": "Functional (data issue)",
    "BASIS": "Basis (system / connection)",
}


def _trim(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def ticket_summary(a: dict[str, Any]) -> str:
    error = a.get("runtime_error") or a.get("error_message") or "cancelled"
    return _trim(f"[{a.get('category') or 'UNCLASSIFIED'}] SAP job {a.get('job_name') or '-'}: {error}", SUMMARY_LIMIT)


def ticket_description(a: dict[str, Any]) -> str:
    p = a.get("payload") or {}
    conf = a.get("confidence")
    handled = _CATEGORY.get(a.get("category") or "", "Not classified")
    if conf is not None:
        handled += f" (confidence {conf:.0%})"
    if a.get("classification_source") == "rules":
        handled += " - rule-based, AI unavailable"
    where = ""
    if p.get("error_program"):
        where = f" in {p.get('error_program')} line {p.get('error_line') or '?'}"
    joblog = "\n".join(p.get("joblog") or []) or p.get("joblog_text") or "-"
    text = (
        f"h3. Summary\n{a.get('summary') or '-'}\n\n"
        f"h3. Triage\n"
        f"* *Handled by:* {handled}\n"
        f"* *Fixable by the agent:* {'yes' if a.get('fixable_by_agent') else 'no'}\n\n"
        f"h3. Root cause\n{a.get('root_cause') or '-'}\n\n"
        f"h3. Recommendation\n{a.get('recommendation') or '-'}\n\n"
        f"h3. SAP details\n"
        f"* *Alert:* {a.get('alert_id')}\n"
        f"* *System / client:* {a.get('system') or '-'} / {p.get('client') or '-'}\n"
        f"* *Job:* {a.get('job_name') or '-'} ({p.get('job_count') or '-'}), ended {p.get('end_time') or '-'} "
        f"{p.get('timezone') or ''}\n"
        f"* *Program / variant:* {a.get('program') or '-'} / {a.get('variant') or '-'}\n"
        f"* *Error:* {a.get('runtime_error') or a.get('error_message') or '-'}{where}\n\n"
        f"h3. Job log\n{{noformat}}\n{joblog}\n{{noformat}}\n"
    )
    return _trim(text, TEXT_LIMIT)


def status_comment(from_status: str | None, to_status: str, actor: str, note: str) -> str:
    head = f"Status *{from_status}* → *{to_status}*" if from_status else f"Status *{to_status}*"
    text = f"{head} (by {actor})"
    if note:
        text += f"\n{note}"
    return _trim(text, TEXT_LIMIT)
