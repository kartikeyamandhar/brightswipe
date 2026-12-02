"""Live roles: which postings are kept, what's read from them, and the 30-minute refresh."""

from datetime import datetime, timedelta, timezone

import pytest

import job_boards as jb

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("title, kept", [
    ("Software Engineer Intern (Summer 2027)", True),
    ("Software Engineer, New Grad", True),
    ("Machine Learning Engineer Intern", True),
    ("[2027] Software Engineer, Early Career", True),
    ("Senior Software Engineer", False),
    ("Software Engineer", False),
    ("High School Internship, Software Engineering", False),
    ("Mechanical Engineering Intern", False),
    ("Recruiting Coordinator Intern", False),
    ("AI Research Scientist, New Grad", False),
    ("PhD Intern, Software Engineer - Graphics", False),
])
def test_only_early_career_software_titles_are_kept(title, kept):
    assert jb.wanted_title(title) is kept


@pytest.mark.parametrize("place, us", [
    ("San Francisco, CA", True), ("New York, NY; London, UK", True), ("Remote - US", True),
    ("Bellevue, Washington", True), ("US-WA-Bellevue", True), ("Toronto, ON, CA", False),
    ("London, UK", False), ("Remote (Canada)", False), ("San Mateo, CA, United States", True),
])
def test_us_locations(place, us):
    assert jb.us_location(place) is us


@pytest.mark.parametrize("text, summary", [
    ("This role is not eligible for visa or immigration sponsorship, now or in the future.", "Won’t sponsor"),
    ("Candidates must be able to work without the need for current or future sponsorship.", "Won’t sponsor"),
    ("Must be a U.S. citizen to obtain a security clearance.", "Won’t sponsor"),
    ("We do sponsor and take over sponsorship of employment visas for this role.", "May sponsor"),
    ("Visa sponsorship is available for this position.", "May sponsor"),
    ("We comply with export laws without sponsorship for an export license.", "Posting doesn’t say"),
    ("Build great things with a great team.", "Posting doesn’t say"),
])
def test_sponsorship_reads_what_the_posting_says(text, summary):
    signal = jb.sponsorship(text)
    assert signal["summary"] == summary
    assert bool(signal.get("excludes")) is (summary == "Won’t sponsor")


@pytest.mark.parametrize("text, window", [
    ("Graduation Date: Fall 2026-Summer 2027", ["2026-09", "2027-08"]),
    ("Undergrad Intern (Grad Year: Spring 2028)", ["2028-03", "2028-06"]),
    ("Software Engineer, New Grad (Dec 2026)", ["2026-12", "2026-12"]),
    ("graduating by June 2028", ["2000-01", "2028-06"]),
    ("graduating December 2027 or later", ["2027-12", "2099-12"]),
    ("A great internship.", None),
])
def test_graduation_windows(text, window):
    assert jb.grad_window(text) == window


HTML = """&lt;p&gt;You’ll join the payments team as an intern and ship real code with a mentor alongside you every week.&lt;/p&gt;
&lt;h3&gt;What you’ll do&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Build REST APIs in Python&lt;/li&gt;&lt;li&gt;Write tests&lt;/li&gt;&lt;/ul&gt;
&lt;p&gt;&lt;strong&gt;Requirements&lt;/strong&gt;&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Experience with Java or Python and SQL&lt;/li&gt;&lt;/ul&gt;
&lt;h3&gt;Nice to have&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Docker, Acme and Kubernetes&lt;/li&gt;&lt;/ul&gt;"""


def test_a_greenhouse_posting_becomes_a_role():
    employer = jb.employer_for({"source": "greenhouse", "board": "acme", "name": "Acme"})
    lines = jb.posting_lines(html=HTML)
    role = jb.role(employer, "gh-acme-1", "Software Engineer Intern", "Austin, TX", "Internship", lines,
                   "\n".join(line["text"] for line in lines), "https://x", ["gh:acme:q1"])
    assert role["required"] == ["Java", "Python", "SQL"] and role["preferred"] == ["Docker", "Kubernetes"]
    assert role["work"] == ["Build REST APIs in Python", "Write tests"]
    assert role["description"].startswith("You’ll join the payments team")
    assert role["sponsorship"]["label"] == "Unknown" and role["form"] == ["gh:acme:q1"]


def test_greenhouse_questions_skip_what_the_profile_covers_and_keep_the_rest():
    detail = {
        "questions": [
            {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text", "values": []}]},
            {"label": "Resume/CV", "required": True, "fields": [{"name": "resume", "type": "input_file", "values": []}]},
            {"label": "Will you now or in the future require sponsorship?", "required": True,
             "fields": [{"name": "question_1", "type": "multi_value_single_select", "values": [{"label": "Yes", "value": 1}, {"label": "No", "value": 0}]}]},
            {"label": "Why Acme?", "required": False, "fields": [{"name": "question_2", "type": "textarea", "values": []}]},
            {"label": "Transcript", "required": False, "fields": [{"name": "question_3", "type": "input_file", "values": []}]},
        ],
        "compliance": [{"type": "eeoc", "questions": [{"label": "VeteranStatus", "required": False, "fields": [
            {"name": "veteran_status", "type": "multi_value_single_select", "values": [{"label": "I am not a protected veteran", "value": "1"}]}]}]}],
    }
    found = jb.greenhouse_questions("acme", detail)
    assert list(found) == ["gh:acme:question_1", "gh:acme:question_2", "gh:acme:veteran_status"]
    assert found["gh:acme:question_1"]["choices"] == ["Yes", "No"] and found["gh:acme:question_2"]["long"]
    assert found["gh:acme:veteran_status"] == {
        "text": "Veteran status", "type": "choice", "required": False,
        "choices": ["I am not a protected veteran"], "sensitive": "Demographics",
    }


@pytest.fixture
def boards(monkeypatch):
    calls = []

    def fetch_all(now=None, boards=None):
        calls.append(now)
        failed = len(calls) > 1 and fail["now"]
        employers = [{"id": "gh-acme", "name": "Acme", "jobs": [] if failed else [{"id": "gh-acme-1"}]}]
        return {"fetched_at": now.isoformat(), "employers": employers, "questions": {}, "errors": ["Acme"] if failed else []}

    fail = {"now": False}
    monkeypatch.setattr(jb, "fetch_all", fetch_all)
    monkeypatch.setattr(jb, "load_snapshot", lambda: None)
    monkeypatch.setattr(jb, "save_snapshot", lambda snapshot: None)
    monkeypatch.setitem(jb._cache, "live", None)
    monkeypatch.setitem(jb._cache, "next_try", datetime.min.replace(tzinfo=timezone.utc))
    return calls, fail


def test_roles_are_fetched_at_most_every_30_minutes(boards):
    calls, _ = boards
    jb.refresh(NOW)
    jb.refresh(NOW + timedelta(minutes=29))
    assert len(calls) == 1
    jb.refresh(NOW + timedelta(minutes=30))
    assert len(calls) == 2


def test_if_every_board_fails_the_last_good_roles_stay_up(boards):
    calls, fail = boards
    first = jb.refresh(NOW)
    fail["now"] = True
    assert jb.refresh(NOW + timedelta(minutes=31)) is first
    jb.refresh(NOW + timedelta(minutes=32))
    assert len(calls) == 2  # Waits a few minutes before trying again.
    jb.refresh(NOW + timedelta(minutes=31) + jb.RETRY)
    assert len(calls) == 3


def test_a_fresh_snapshot_from_another_server_is_used_instead_of_fetching(boards, monkeypatch):
    calls, _ = boards
    stored = {"fetched_at": (NOW - timedelta(minutes=10)).isoformat(), "employers": [], "questions": {}, "errors": []}
    monkeypatch.setattr(jb, "load_snapshot", lambda: stored)
    assert jb.refresh(NOW) is stored and calls == []


def test_the_live_catalog_keeps_the_sample_profile_questions():
    sample = {"questions": {"a": {}}, "profile_fields": {"email": "Email"}, "common_questions": ["a"]}
    live = {"fetched_at": NOW.isoformat(), "employers": [], "questions": {"gh:x:q": {}}, "errors": []}
    jb._cache.update(live=live, merged=None, next_try=datetime.max.replace(tzinfo=timezone.utc))
    try:
        merged = jb.live_catalog(sample)
        assert set(merged["questions"]) == {"a", "gh:x:q"} and merged["profile_fields"] == {"email": "Email"}
    finally:
        jb._cache.update(live=None, merged=None, next_try=datetime.min.replace(tzinfo=timezone.utc))
