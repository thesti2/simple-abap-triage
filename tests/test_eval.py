"""Triage eval (docs/features/eval-triage.md): eval set, routing metrics, solution judge."""

import pytest

from app.pipeline.evaluation import (TEAMS, accuracy, confusion, load_cases, meets_targets, per_team, report,
                                     run_eval, solution_pass_rate)
from app.pipeline.judge import JudgeScore, LLMJudge, Reference, build_judge_prompt
from app.schemas import TriageResult


def _result(category="DEVELOPER", rc="r", rec="x"):
    return TriageResult(category=category, confidence=1, summary="s", root_cause=rc, recommendation=rec,
                        fixable_by_agent=category == "DEVELOPER")


class Always:
    def __init__(self, category="DEVELOPER"):
        self.category = category

    def __call__(self, alert):
        return _result(self.category), "llm"


class Perfect:
    """Classifier that always returns the expected team (looked up by alert id)."""

    def __init__(self, cases):
        self.by_id = {c.alert.alert_id: c.expected for c in cases}

    def __call__(self, alert):
        return _result(self.by_id[alert.alert_id]), "llm"


def _score(rca=5, fix=5, halluc=False):
    return JudgeScore(reasoning="r", rca_score=rca, fix_score=fix, hallucination=halluc)


# ---------------------------------------------------------------- eval set
def test_eval_set_is_valid_and_balanced():
    cases = load_cases()
    assert len(cases) >= 20
    assert len({c.id for c in cases}) == len(cases)
    assert len({c.alert.alert_id for c in cases}) == len(cases)
    for team in TEAMS:
        assert sum(c.expected == team for c in cases) >= 6, team
    for c in cases:
        assert c.reference.root_cause and c.reference.must_mention, c.id


def test_demo_cases_reuse_fixture_payloads():
    ids = {c.id: c for c in load_cases()}
    assert ids["demo_div0"].alert.runtime_error == "COMPUTE_INT_ZERODIVIDE"
    assert ids["demo_rfc"].expected == "BASIS"


# ---------------------------------------------------------------- routing metrics
def test_routing_metrics_with_constant_classifier():
    cases = load_cases()
    outcomes = run_eval(Always("DEVELOPER"), cases)
    n_dev = sum(c.expected == "DEVELOPER" for c in cases)
    assert accuracy(outcomes) == n_dev / len(cases)
    m = confusion(outcomes)
    assert m["BASIS"]["DEVELOPER"] == sum(c.expected == "BASIS" for c in cases)
    assert m["FUNCTIONAL"]["FUNCTIONAL"] == 0
    t = per_team(outcomes)
    assert t["DEVELOPER"]["recall"] == 1.0
    assert t["DEVELOPER"]["precision"] == n_dev / len(cases)
    assert t["BASIS"]["recall"] == 0.0
    assert t["BASIS"]["precision"] == 1.0  # never predicted -> nothing wrong


def test_perfect_classifier_meets_routing_target_without_judge():
    cases = load_cases()
    outcomes = run_eval(Perfect(cases), cases)
    assert accuracy(outcomes) == 1.0
    assert meets_targets(outcomes, judged=False)
    assert not meets_targets(outcomes, judged=True)  # judged run with no scores -> 0 % solution


# ---------------------------------------------------------------- solution judge
@pytest.mark.parametrize("rca,fix,halluc,passed", [
    (5, 5, False, True), (4, 4, False, True), (3, 5, False, False), (5, 3, False, False), (5, 5, True, False),
])
def test_judge_pass_rule(rca, fix, halluc, passed):
    assert _score(rca, fix, halluc).passed is passed


def test_judge_scores_out_of_range_rejected():
    with pytest.raises(ValueError):
        _score(rca=6)
    with pytest.raises(ValueError):
        Reference(root_cause="x", must_mention=[])


def test_run_eval_with_judge_and_report():
    cases = load_cases()
    seen = []

    def judge(alert, expected, reference, result):
        seen.append((alert.alert_id, expected, reference.root_cause))
        return _score(5, 5) if expected == "DEVELOPER" else _score(2, 3)

    outcomes = run_eval(Perfect(cases), cases, judge)
    assert len(seen) == len(cases)
    n_dev = sum(c.expected == "DEVELOPER" for c in cases)
    assert solution_pass_rate(outcomes) == n_dev / len(cases)
    assert not meets_targets(outcomes, judged=True)
    text = report(outcomes)
    assert "solution pass rate" in text and "confusion" in text and "judge: r" in text


def test_judge_prompt_contains_reference_and_answer():
    case = next(c for c in load_cases() if c.id == "demo_rfc")
    answer = _result("BASIS", rc="Destination missing", rec="Create it in SM59")
    text = build_judge_prompt(case.alert, case.expected, case.reference, answer)
    for fact in ("CALL_FUNCTION_NO_DEST", "Expected team\nBASIS", case.reference.root_cause,
                 case.reference.must_mention[0], "Destination missing", "Create it in SM59", "team BASIS"):
        assert fact in text


class _FakeStructured:
    def __init__(self, result):
        self.result, self.messages = result, None

    def invoke(self, messages, **_k):
        self.messages = messages
        return self.result


class _FakeLLM:
    def __init__(self, structured):
        self.structured, self.schema = structured, None

    def with_structured_output(self, schema, method=None):
        self.schema = schema
        return self.structured


def test_llm_judge_uses_structured_output():
    case = load_cases()[0]
    fake = _FakeLLM(_FakeStructured({"reasoning": "ok", "rca_score": 4, "fix_score": 5, "hallucination": False}))
    score = LLMJudge(fake)(case.alert, case.expected, case.reference, _result())
    assert fake.schema is JudgeScore
    assert isinstance(score, JudgeScore) and score.passed
    assert case.reference.root_cause in fake.structured.messages[1].content


# ---------------------------------------------------------------- live (OpenRouter)
def _live():
    from app.config import get_settings
    from app.llm import get_llm
    from app.pipeline.classifier import LLMClassifier

    s = get_settings()
    js = s.model_copy(update={"model": s.judge_model or s.model})
    return (LLMClassifier(get_llm(s), method=s.structured_output_method),
            LLMJudge(get_llm(js), method=s.structured_output_method))


@pytest.mark.live
def test_live_eval_meets_targets():
    """Real OpenRouter calls on the whole eval set: routing >= 90 %, solution pass >= 80 %."""
    clf, judge = _live()
    outcomes = run_eval(clf, judge=judge)
    print("\n" + report(outcomes))
    assert all(o.source == "llm" for o in outcomes)
    assert meets_targets(outcomes, judged=True)


@pytest.mark.live
def test_live_judge_rejects_wrong_answer():
    """Sanity check of the judge itself: a wrong root cause and fix must score low."""
    _, judge = _live()
    case = next(c for c in load_cases() if c.id == "demo_rfc")
    wrong = _result("DEVELOPER", rc="Division by zero in the custom program.",
                    rec="Add a zero check before the division and transport the fix.")
    score = judge(case.alert, case.expected, case.reference, wrong)
    assert score.rca_score <= 2 and score.fix_score <= 2 and not score.passed
