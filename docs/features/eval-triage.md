# Feature: Triage eval – team routing + solution accuracy

- **Status:** done
- **Owner:** <TEAM>
- **Related:** [`mvp-triage.md`](mvp-triage.md) (classifier), `PLAN.md` § Phase 3.1–3.2

## Goal
Measure, repeatably and offline from SAP, whether the triage classifier (1) routes an alert to the right team
(Developer / Functional / Basis, where Basis is the "Operation" team) and (2) proposes an accurate root cause
and fix. Run it before changing the prompt, model or routing rules, so regressions show up as numbers.

## Flow
1. The eval set (`tests/fixtures/eval_classification.json`) holds synthetic cancelled-job payloads. Each has the
   expected team and a reference: `root_cause` plus `must_mention` key points of a correct fix.
2. The runner (`app/pipeline/evaluation.py`) calls the real classifier (`LLMClassifier`) for every case.
3. **Routing:** the category is compared with the expected team. Output: accuracy, per-team precision/recall and
   a confusion matrix.
4. **Solution:** an LLM judge (`app/pipeline/judge.py`) compares the model's `root_cause` + `recommendation` with
   the reference. It scores RCA 1–5 and fix 1–5, and flags hallucination (incident facts the alert does not
   support). A case passes when both scores are ≥ 4 and it is not flagged.
5. Optionally, the same run is recorded as a LangSmith experiment (dataset `abap-triage-classification`).

## Requirements
- Targets: routing accuracy ≥ 90 %, solution pass rate ≥ 80 %. The CLI exits non-zero below either target.
- ≥ 6 cases per team, including tricky ones where the dump location misleads (an RFC error in a Z program is
  Basis; missing master data raised by a Z program is Functional).
- Judge model configurable (`JUDGE_MODEL`, falls back to `MODEL`); a different model than the classifier is
  recommended to reduce self-grading bias.
- `--no-judge` runs routing only (cheaper).
- Synthetic data only.

## Out of scope
- Evaluating the fix sub-agent's ABAP change / test document (needs SAP DEV; possible later phase).
- Real production dumps. Adding them needs Data Owner and AI CoE authorisation (AUP Clause 12.2.c) and anonymisation.
- Chat agent answer quality.

## Design notes
- `JudgeScore` = structured output of the judge; `passed` is computed in code, not by the LLM.
- The judge sees the same alert text as the classifier (`build_prompt`), the expected team, the reference and the
  model output.
- LangSmith dataset sync adds new cases and updates examples whose inputs/outputs changed.

## Open questions
- [ ] Have an SAP SME review the reference answers (they bound the eval's quality).

## Success checklist
- [x] Eval set: 20 cases (7 Developer, 6 Functional, 7 Basis), every case has a reference – verified by `tests/test_eval.py`
- [x] Routing metrics (accuracy, per-team precision/recall, confusion matrix) – verified by `tests/test_eval.py`
- [x] Judge pass/fail logic, prompt content, structured output – verified by `tests/test_eval.py` (stub LLM)
- [x] Live run meets both targets – `uv run python -m app.pipeline.evaluation`: routing 20/20, solution 20/20
      (mean RCA 5.0, fix 4.8; classifier = judge model)
- [x] Judge rejects a deliberately wrong answer – `test_live_judge_rejects_wrong_answer`
- [x] Unit tests added and `uv run pytest` passes
- [x] Docs updated (README, PLAN.md, `.env.example`)
- [x] No private information in committed files
