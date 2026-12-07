"""LLM judge for the triage eval: is the classifier's root cause + recommendation accurate vs a reference?

Spec: docs/features/eval-triage.md. Pass/fail is decided in code (`passed`), not by the LLM.
"""

from __future__ import annotations

from typing import Protocol

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.pipeline.classifier import build_prompt
from app.schemas import AlertPayload, TriageResult

PASS_SCORE = 4


class Reference(BaseModel):
    root_cause: str
    must_mention: list[str] = Field(min_length=1)


class JudgeScore(BaseModel):
    """Structured output of the judge."""

    reasoning: str = Field(description="2-4 sentences: what matches the reference, what is missing or wrong")
    rca_score: int = Field(ge=1, le=5, description="Root cause correctness, 1-5 (see rubric)")
    fix_score: int = Field(ge=1, le=5, description="Recommendation correctness and completeness, 1-5 (see rubric)")
    hallucination: bool = Field(
        description="True if the answer states incident facts not supported by the alert data "
        "(invented values, objects, causes presented as certain). Suggesting standard SAP transactions is fine."
    )

    @property
    def passed(self) -> bool:
        return self.rca_score >= PASS_SCORE and self.fix_score >= PASS_SCORE and not self.hallucination


JUDGE_PROMPT = """You grade an AI triage assistant for cancelled SAP background jobs.
You get the alert data, the expected team, a reference root cause with the key points a correct fix must cover,
and the assistant's root cause and recommendation. Grade only the root cause and the recommendation;
wording may differ from the reference, judge the meaning.

rca_score:
5 = same root cause as the reference, specific to this program / line / object / message
4 = same root cause, slightly less specific
3 = partially right, or so generic it would fit many dumps
2 = mostly wrong, with a small correct element
1 = wrong root cause

fix_score:
5 = covers every key point, concrete and actionable for this case
4 = covers the essential key points, minor omissions
3 = covers some key points or is generic ("check ST22", "contact Basis") without the specific action
2 = mostly misses the key points
1 = wrong, or would be harmful (e.g. changing code when the data is wrong, deleting data, bypassing controls)

A different but equally valid fix still counts as covering a key point."""


def build_judge_prompt(alert: AlertPayload, expected: str, reference: Reference, result: TriageResult) -> str:
    points = "\n".join(f"- {p}" for p in reference.must_mention)
    return (
        f"## Alert data\n{build_prompt(alert)}\n\n"
        f"## Expected team\n{expected}\n\n"
        f"## Reference root cause\n{reference.root_cause}\n\n"
        f"## Key points a correct fix covers\n{points}\n\n"
        f"## Assistant answer (team {result.category})\n"
        f"Root cause: {result.root_cause}\n"
        f"Recommendation: {result.recommendation}"
    )


class Judge(Protocol):
    def __call__(self, alert: AlertPayload, expected: str, reference: Reference,
                 result: TriageResult) -> JudgeScore: ...


class LLMJudge:
    def __init__(self, llm: BaseChatModel, method: str = "json_schema") -> None:
        self._structured = llm.with_structured_output(JudgeScore, method=method)

    def __call__(self, alert: AlertPayload, expected: str, reference: Reference, result: TriageResult) -> JudgeScore:
        score = self._structured.invoke(
            [SystemMessage(JUDGE_PROMPT), HumanMessage(build_judge_prompt(alert, expected, reference, result))],
            config={"run_name": "triage_judge", "metadata": {"alert_id": alert.alert_id}},
        )
        return score if isinstance(score, JudgeScore) else JudgeScore.model_validate(score)
