"""No behavior ships unless the recorded evals cover exactly this code and pass."""

import json
import sys
from pathlib import Path

import matching
import tailoring
import workflow

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
import run as evals  # noqa: E402

RECORD = json.loads((ROOT / "evals" / "results.json").read_text(encoding="utf-8"))


def test_recorded_evals_match_this_code():
    assert RECORD["version"] == matching.BEHAVIORS["version"]
    assert RECORD["fingerprint"] == evals.fingerprint(), "Behavior changed. Run: python evals/run.py --record"


def test_recorded_evals_pass_every_bar():
    assert set(RECORD["scores"]) == set(matching.BEHAVIORS["bars"])
    assert all(evals.passed(name, score) for name, score in RECORD["scores"].items())


def test_recorded_scores_are_reproducible():
    assert evals.run()[0] == RECORD["scores"]


def test_evals_catch_answers_reused_across_different_choices(monkeypatch):
    monkeypatch.setattr(workflow, "question_signature", lambda q: (workflow.wording(q["text"]), q["type"]))
    assert not evals.passed("needs_answer_authorization", evals.run()[0]["needs_answer_authorization"])


def test_evals_catch_missing_freshness(monkeypatch):
    monkeypatch.setattr(workflow, "stale_reason", lambda confirmed_at, now, email=None: None)
    assert not evals.passed("needs_answer_authorization", evals.run()[0]["needs_answer_authorization"])


def test_evals_catch_a_disabled_grounding_check(monkeypatch):
    monkeypatch.setattr(tailoring, "grounded", lambda *args: True)
    assert not evals.passed("resume_grounding", evals.run()[0]["resume_grounding"])


def test_evals_catch_invented_match_reasons(monkeypatch):
    original = matching.score_resume

    def inflated(facts, graduation, job):
        result = original(facts, graduation, job)
        result["have"] += [{"skill": item["skill"], "from": None} for item in result["missing"]]
        return result

    monkeypatch.setattr(matching, "score_resume", inflated)
    assert not evals.passed("match_reason_true", evals.run()[0]["match_reason_true"])
