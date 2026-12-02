"""AI rewrites reach the student only when they add no claim the résumé doesn't make."""

import json
from types import SimpleNamespace

import pytest

import rewording
import tailoring
from resume import parse

LINES = [
    "Avery Chen", "Skills", "Languages: Python, SQL, Docker, Git",
    "Experience", "Software Developer, Campus IT, June 2025 to present",
    "• Helped build scripts that sync 12,000 student records into PostgreSQL nightly with Python",
    "• Wrote unit tests for a ticket routing service",
    "Projects", "Inventory API",
    "• Designed SQL tables, reducing report time from 40 seconds to 6",
]
JOB = {"id": "j", "title": "Backend Intern", "required": ["Python", "SQL", "PostgreSQL"], "preferred": ["Docker"]}
SYNC = 5


def kept(after, line=SYNC):
    found = tailoring.suggest(LINES, JOB, {}, [{"line": line, "after": after}])
    return [item for item in found if item["kind"] == "reword"]


def test_a_reordered_bullet_using_its_own_words_is_kept():
    after = "Helped build Python scripts that sync 12,000 student records into PostgreSQL nightly"
    [edit] = kept(after)
    assert edit["after"] == after and edit["skills"] == ["Python", "PostgreSQL"]


def test_a_bullet_mark_from_the_model_is_not_doubled():
    [edit] = kept("• Helped build Python scripts that sync 12,000 student records into PostgreSQL nightly")
    assert edit["after"].startswith("Helped")


def test_dropping_a_word_that_limits_the_claim_is_blocked():
    assert kept("Wrote unit tests", line=6) != []  # Shorter is fine when nothing limiting goes.
    assert kept("Built Python scripts that sync 12,000 student records into PostgreSQL nightly") == []


@pytest.mark.parametrize("after", [
    "• Built Python scripts that sync 12,000 student records into PostgreSQL nightly",  # drops "helped"
    "• Helped build scripts that sync 120,000 student records into PostgreSQL nightly with Python",  # changes a number
    "• Helped build scripts that sync 12,000 records into PostgreSQL nightly with Python for 3 teams",  # adds a number
    "• Led a team building Python scripts that sync 12,000 student records into PostgreSQL nightly",  # new claim
    "• Helped build scalable Python scripts that sync 12,000 student records into PostgreSQL nightly",  # new adjective
    "• Helped build Python and Kubernetes scripts that sync 12,000 student records into PostgreSQL",  # skill not on résumé
    "• Helped build scripts that sync 12,000 student records into PostgreSQL nightly with Python " + "x" * 60,  # padding
])
def test_rewrites_that_inflate_the_claim_are_blocked(after):
    assert kept(after) == []


def test_a_rewrite_of_a_line_that_is_not_a_bullet_is_blocked():
    assert kept("Python Software Developer, Campus IT, June 2025 to present", line=4) == []


def test_unknown_lines_and_junk_are_ignored():
    assert tailoring.suggest(LINES, JOB, {}, [{"line": 999, "after": "x"}, {"after": "y"}]) == tailoring.suggest(LINES, JOB, {})


def test_an_accepted_rewrite_is_applied_and_checked_again():
    [edit] = kept("• Helped build Python scripts that sync 12,000 student records into PostgreSQL nightly")
    items = tailoring.apply(LINES, [edit])
    assert items[SYNC]["text"] == edit["after"]
    with pytest.raises(ValueError):
        tailoring.apply(LINES, [{**edit, "after": edit["after"] + " at Google"}])


class FakeClient:
    def __init__(self, text, stop="end_turn"):
        self.text, self.stop, self.sent = text, stop, None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.sent = kwargs
        return SimpleNamespace(
            stop_reason=self.stop, content=[SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=500),
        )


def test_propose_asks_once_with_structured_output_and_prices_the_call():
    client = FakeClient(json.dumps({"rewrites": [{"line": SYNC, "after": "x"}]}))
    rewrites, cost = rewording.propose(LINES, JOB, client)
    assert rewrites == [{"line": SYNC, "after": "x"}]
    assert cost == pytest.approx(1000 * 4 / 1e6 + 500 * 20 / 1e6)
    sent = client.sent
    assert sent["model"] == "claude-opus-5-5" and sent["fallbacks"] == "default"
    assert sent["output_config"]["format"]["type"] == "json_schema" and "thinking" not in sent
    assert "12,000 student records" in sent["messages"][0]["content"]


@pytest.mark.parametrize("text, stop", [("not json", "end_turn"), ('{"rewrites": []}', "refusal"), ("{}", "end_turn")])
def test_a_refusal_or_bad_output_proposes_nothing_but_still_counts_cost(text, stop):
    rewrites, cost = rewording.propose(LINES, JOB, FakeClient(text, stop))
    assert rewrites == [] and cost > 0


def test_nothing_is_asked_without_bullets_or_skills():
    assert rewording.propose(["Name", "Skills", "Python"], JOB, FakeClient("{}")) == ([], 0.0)


def test_rewording_is_off_without_a_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not rewording.enabled()


def test_the_planning_estimate_stays_inside_the_cost_bar():
    prompt, _ = rewording.request(LINES, JOB)
    assert rewording.estimate(len(prompt)) < 0.04
