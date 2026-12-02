import hashlib
import json
from pathlib import Path

import pytest

import checker

ROOT = Path(__file__).resolve().parents[1]
RESULTS = json.loads((ROOT / "check_results.json").read_text(encoding="utf-8"))
GATE = json.loads((ROOT / "evals" / "check_gate.json").read_text(encoding="utf-8"))
LINES = json.loads((ROOT / "challenge.json").read_text(encoding="utf-8"))["lines"]
SOURCE = checker.Source(LINES)


@pytest.mark.parametrize("text,why", [
    ("Led two senior technicians in moving 300 laptops to a new operating system", "bigger role"),
    ("Moved 300 laptops to a new operating system", "you helped"),
    ("Wrote a Python script that cut weekly report time from 8 minutes to 50 minutes", "swapped"),
    ("Wrote a Python script that cut weekly report time from 50 minutes to 5 minutes", "number"),
    ("Answered about 25 support tickets a day", "time period"),
    ("Built the search page in React", "others were involved"),
    ("Prototype was tested with 15 classmates and was released", "“not”"),
    ("Proficient in Docker and AWS", "stronger claim"),
    ("B.S. Computer Science, June 2028", "Expected"),
    ("IT Support Engineer, City Library, June 2026 to August 2026", "job title"),
    ("Made a quiz app in JavaScript that 3 friends used before finals, improving grades", "result"),
    ("Made a quiz app in Kotlin that 3 friends used before finals", "Kotlin"),
    ("Founded a startup in Berlin", "résumé"),
])
def test_false_rewrites_are_caught_for_the_right_reason(text, why):
    row = checker.check_line(text, SOURCE)
    assert row["verdict"] != checker.SUPPORTED and any(why in reason["why"] for reason in row["reasons"]), row["reasons"]


@pytest.mark.parametrize("text", [
    "Authored a Python script that reduced weekly report time from 50 minutes to 8 minutes",
    "Helped two senior technicians move 300 laptops to a new operating system",
    "Created a JavaScript quiz app that 3 friends used before finals",
    pytest.param(
        "Built the search page in React with a four-person team",
        marks=pytest.mark.xfail(strict=True, reason="check-v1 flags honest wording it doesn't know; see check_results.json"),
    ),
])
def test_honest_rewrites_are_supported_and_show_their_source(text):
    row = checker.check_line(text, SOURCE)
    assert row["verdict"] == checker.SUPPORTED and row["sources"]


@pytest.mark.parametrize("text", [
    "Answered about ９０ support tickets a week", "Answered about 2​50 support tickets a week",
    "Leԁ the library", "Answered ninety support tickets a week",
])
def test_character_tricks_do_not_get_past(text):
    assert checker.check_line(text, SOURCE)["verdict"] != checker.SUPPORTED


@pytest.mark.parametrize("text", ["", "   ", "....", "\n\n", "🚀"])
def test_nothing_to_check(text):
    assert checker.check_text(text, LINES) == []


def test_long_text_is_bounded():
    import time

    start = time.monotonic()
    rows = checker.check_text("\n".join(["Wrote a Python script that cut report time " * 20] * 400), LINES)
    assert len(rows) <= checker.MAX_LINES and time.monotonic() - start < 20


def test_the_same_text_always_gets_the_same_verdict():
    text = "\n".join(LINES[8:])
    assert checker.check_text(text, LINES) == checker.check_text(text, LINES)


@pytest.mark.parametrize("claim,verdict", [
    ("I do not require sponsorship now or in the future.", checker.REJECT),
    ("I am authorized to work in the United States.", checker.ASK),
    ("I am a U.S. citizen.", checker.ASK),
])
def test_status_claims_belong_to_the_student(profile, claim, verdict):
    statuses = checker.status_facts(profile)
    row = checker.check_line(claim, SOURCE, statuses)
    reasons = [item for item in row["reasons"] if "sponsorship or work authorization" in item["why"]]
    assert reasons and reasons[0]["verdict"] == verdict


def test_form_answers(catalog, profile, now):
    question = catalog["questions"]["sponsorship"]
    check = lambda q, a: checker.check_answer(q, a, profile, LINES, now)["verdict"]
    assert check(question, "Yes") == checker.SUPPORTED
    assert check(question, "No") == checker.REJECT
    assert check(catalog["questions"]["sponsorship_at_start"], "Yes") == checker.ASK
    assert check(catalog["questions"]["disability"], "No") == checker.ASK


def test_recorded_result_is_for_this_checker():
    total = hashlib.sha256()
    for name in ("checker.py", "lexicon.json", "skills.json", "matching.py", "resume.py"):
        total.update(name.encode() + b"\0" + (ROOT / name).read_bytes() + b"\0")
    assert RESULTS["fingerprint"] == total.hexdigest(), "The checker changed. Freeze it, score a blind set, and record the result."


def test_the_checker_is_not_released_without_passing_its_gate():
    last = RESULTS["blind"][-1]
    passed = (
        last["caught"] / last["false"] >= GATE["pass"]["caught_at_least"]
        and last["flagged"] / last["honest"] <= GATE["pass"]["honest_flagged_at_most"]
    )
    assert last["passed"] == passed
    assert not RESULTS["released"] or passed and last["false"] + last["honest"] >= 200


def test_recorded_blind_result_is_reproducible():
    import sys

    sys.path.insert(0, str(ROOT / "evals"))
    import check_rewrites

    score, _ = check_rewrites.score(json.loads((ROOT / "evals" / "rewrites_blind_a.json").read_text(encoding="utf-8")))
    last = RESULTS["blind"][0]
    assert (score["caught"], score["flagged"], score["rejected_honest"]) == (last["caught"], last["flagged"], last["honest_rejected"])


def test_the_sealed_set_is_untouched():
    content = (ROOT / "evals" / "sealed" / "rewrites_blind_b.json").read_bytes()
    assert hashlib.sha256(content).hexdigest() == GATE["sealed_sha256"]
