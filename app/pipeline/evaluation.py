"""Triage eval: team routing + solution accuracy (LLM judge). Spec: docs/features/eval-triage.md

Run locally:            uv run python -m app.pipeline.evaluation [--no-judge]
Also track in LangSmith: uv run python -m app.pipeline.evaluation --langsmith
(dataset "abap-triage-classification", one experiment per run,
 metrics "correct_category", "rca_score", "fix_score", "solution_pass")
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.pipeline.classifier import Classifier, LLMClassifier
from app.pipeline.judge import Judge, JudgeScore, LLMJudge, Reference
from app.schemas import AlertPayload, TriageResult

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
DATASET = "abap-triage-classification"
TEAMS = ("DEVELOPER", "FUNCTIONAL", "BASIS")
TARGET_ACCURACY = 0.9
TARGET_SOLUTION = 0.8
_DEFAULTS = {"source": "SAP", "system": "XYZ", "client": "100", "job_status": "CANCELLED", "job_user": "JOBUSER",
             "scheduled_by": "JOBUSER", "job_count": "10000001", "start_time": "2026-11-01T02:00:00",
             "end_time": "2026-11-01T02:01:00", "timezone": "UTC+8"}


@dataclass
class Case:
    id: str
    expected: str
    alert: AlertPayload
    reference: Reference


def load_cases() -> list[Case]:
    """Cases with `fixture` reuse a full demo payload file; others are merged onto _DEFAULTS."""
    cases = []
    for raw in json.loads((FIXTURES / "eval_classification.json").read_text(encoding="utf-8")):
        if "fixture" in raw:
            data = json.loads((FIXTURES / raw["fixture"]).read_text(encoding="utf-8"))
        else:
            data = {**_DEFAULTS, "alert_id": f"EVAL-{raw['id']}", **raw["alert"]}
        cases.append(Case(raw["id"], raw["expected"], AlertPayload.model_validate(data),
                          Reference.model_validate(raw["reference"])))
    return cases


@dataclass
class Outcome:
    case: Case
    result: TriageResult
    source: str
    score: JudgeScore | None = None

    @property
    def category(self) -> str:
        return self.result.category

    @property
    def correct(self) -> bool:
        return self.category == self.case.expected

    @property
    def solution_passed(self) -> bool:
        return self.score is not None and self.score.passed


def run_eval(classifier: Classifier, cases: list[Case] | None = None, judge: Judge | None = None,
             workers: int = 4) -> list[Outcome]:
    def one(c: Case) -> Outcome:
        result, source = classifier(c.alert)
        score = judge(c.alert, c.expected, c.reference, result) if judge else None
        return Outcome(c, result, source, score)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, cases if cases is not None else load_cases()))


# ---------------------------------------------------------------- metrics
def accuracy(outcomes: list[Outcome]) -> float:
    return sum(o.correct for o in outcomes) / len(outcomes) if outcomes else 0.0


def confusion(outcomes: list[Outcome]) -> dict[str, dict[str, int]]:
    """confusion[expected][predicted] = count."""
    m = {e: {p: 0 for p in TEAMS} for e in TEAMS}
    for o in outcomes:
        m[o.case.expected][o.category] += 1
    return m


def per_team(outcomes: list[Outcome]) -> dict[str, dict[str, float]]:
    """Precision / recall per team (1.0 when there is nothing to measure)."""
    m = confusion(outcomes)
    out = {}
    for t in TEAMS:
        tp = m[t][t]
        predicted = sum(m[e][t] for e in TEAMS)
        actual = sum(m[t].values())
        out[t] = {"precision": tp / predicted if predicted else 1.0, "recall": tp / actual if actual else 1.0,
                  "n": actual}
    return out


def solution_pass_rate(outcomes: list[Outcome]) -> float:
    judged = [o for o in outcomes if o.score is not None]
    return sum(o.solution_passed for o in judged) / len(judged) if judged else 0.0


def mean_scores(outcomes: list[Outcome]) -> tuple[float, float]:
    judged = [o.score for o in outcomes if o.score is not None]
    if not judged:
        return 0.0, 0.0
    return sum(s.rca_score for s in judged) / len(judged), sum(s.fix_score for s in judged) / len(judged)


def report(outcomes: list[Outcome]) -> str:
    lines = []
    for o in outcomes:
        mark = "ok  " if o.correct else "MISS"
        line = f"{mark} {o.case.id:28} expected {o.case.expected:10} got {o.category:10} ({o.result.confidence:.2f}, {o.source})"
        if o.score:
            sol = "pass" if o.score.passed else "FAIL"
            halluc = " hallucination" if o.score.hallucination else ""
            line += f"  solution {sol} rca {o.score.rca_score} fix {o.score.fix_score}{halluc}"
        lines.append(line)
        if o.score and not o.score.passed:
            lines.append(f"     judge: {o.score.reasoning}")

    lines.append("\nconfusion (rows = expected, cols = predicted)")
    lines.append(" " * 12 + "".join(f"{t:>12}" for t in TEAMS))
    for e, row in confusion(outcomes).items():
        lines.append(f"{e:12}" + "".join(f"{row[p]:>12}" for p in TEAMS))
    lines.append("")
    for t, s in per_team(outcomes).items():
        lines.append(f"{t:12} precision {s['precision']:.0%}  recall {s['recall']:.0%}  (n={s['n']})")

    lines.append(f"\nrouting accuracy {accuracy(outcomes):.0%} ({sum(o.correct for o in outcomes)}/{len(outcomes)}), "
                 f"target {TARGET_ACCURACY:.0%}")
    if any(o.score for o in outcomes):
        rca, fix = mean_scores(outcomes)
        lines.append(f"solution pass rate {solution_pass_rate(outcomes):.0%} "
                     f"({sum(o.solution_passed for o in outcomes)}/{len(outcomes)}), target {TARGET_SOLUTION:.0%}; "
                     f"mean rca {rca:.1f}/5, mean fix {fix:.1f}/5")
    return "\n".join(lines)


def meets_targets(outcomes: list[Outcome], judged: bool) -> bool:
    ok = accuracy(outcomes) >= TARGET_ACCURACY
    return ok and (not judged or solution_pass_rate(outcomes) >= TARGET_SOLUTION)


# ---------------------------------------------------------------- LangSmith
def _example(c: Case) -> dict:
    return {"inputs": {"alert": c.alert.model_dump()},
            "outputs": {"category": c.expected, "reference": c.reference.model_dump()},
            "metadata": {"case_id": c.id}}


def sync_langsmith_dataset(cases: list[Case]) -> str:
    """Create the dataset once; add new cases and update changed ones (matched by case_id). Returns the name."""
    from langsmith import Client

    client = Client()
    if client.has_dataset(dataset_name=DATASET):
        ds = client.read_dataset(dataset_name=DATASET)
        known = {(e.metadata or {}).get("case_id"): e for e in client.list_examples(dataset_id=ds.id)}
    else:
        ds = client.create_dataset(DATASET, description="ABAP triage: cancelled-job payload -> expected team + "
                                                        "reference root cause / fix")
        known = {}
    new = []
    for c in cases:
        ex = _example(c)
        old = known.get(c.id)
        if old is None:
            new.append(ex)
        elif old.inputs != ex["inputs"] or old.outputs != ex["outputs"]:
            client.update_example(example_id=old.id, inputs=ex["inputs"], outputs=ex["outputs"])
    if new:
        client.create_examples(dataset_id=ds.id, examples=new)
    return DATASET


def run_langsmith(classifier: Classifier, cases: list[Case], judge: Judge | None) -> Any:
    from langsmith import evaluate

    def target(inputs: dict) -> dict:
        result, source = classifier(AlertPayload.model_validate(inputs["alert"]))
        return {**result.model_dump(), "source": source}

    def correct_category(outputs: dict, reference_outputs: dict) -> bool:
        return outputs["category"] == reference_outputs["category"]

    def solution(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
        s = judge(AlertPayload.model_validate(inputs["alert"]), reference_outputs["category"],
                  Reference.model_validate(reference_outputs["reference"]),
                  TriageResult.model_validate({k: outputs[k] for k in TriageResult.model_fields}))
        return {"results": [
            {"key": "rca_score", "score": s.rca_score, "comment": s.reasoning},
            {"key": "fix_score", "score": s.fix_score},
            {"key": "solution_pass", "score": s.passed},
        ]}

    evaluators = [correct_category] + ([solution] if judge else [])
    return evaluate(target, data=sync_langsmith_dataset(cases), evaluators=evaluators,
                    experiment_prefix="triage-eval", max_concurrency=4)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--langsmith", action="store_true", help="also run as LangSmith experiment on the dataset")
    ap.add_argument("--no-judge", action="store_true", help="routing only, skip the solution judge")
    args = ap.parse_args(argv)

    from app.config import get_settings
    from app.llm import get_llm

    s = get_settings()
    clf = LLMClassifier(get_llm(s), method=s.structured_output_method)
    judge = None
    if not args.no_judge:
        judge_settings = s.model_copy(update={"model": s.judge_model or s.model})
        judge = LLMJudge(get_llm(judge_settings), method=s.structured_output_method)
        print(f"classifier {s.model}, judge {judge_settings.model}\n")
    cases = load_cases()
    outcomes = run_eval(clf, cases, judge)
    print(report(outcomes))
    if args.langsmith:
        run_langsmith(clf, cases, judge)
        print(f"LangSmith experiment recorded on dataset '{DATASET}'")
    return 0 if meets_targets(outcomes, judged=judge is not None) else 1


if __name__ == "__main__":
    sys.exit(main())
