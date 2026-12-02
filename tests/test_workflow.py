from datetime import datetime, timedelta, timezone

import pytest

import workflow

RESUME = {"name": "r.pdf", "label": "R", "sha256": "0" * 64, "lines": [{"text": "A B", "role": "text"}], "id": "1"}


def draft_for(catalog, jobs, profile, now, job_id="northstar-backend"):
    return workflow.prepare_application(catalog, "northstar", jobs[job_id], profile, RESUME, now)


def by_id(draft):
    return {answer["id"]: answer for answer in draft["answers"]}


def test_only_two_labels(catalog, jobs, profile, now):
    labels = {workflow.label(answer) for answer in draft_for(catalog, jobs, profile, now)["answers"]}
    assert labels == {"Saved answer", "Needs an answer"}


def test_exact_answers_are_filled_and_explained(catalog, jobs, profile, now):
    answer = by_id(draft_for(catalog, jobs, profile, now))["sponsorship"]
    assert (answer["value"], workflow.label(answer)) == ("Yes", "Saved answer")
    assert "exact question" in answer["why"] and "Nov 20, 2026" in answer["why"]


def test_changed_choices_and_new_questions_stay_blank(catalog, jobs, profile, now):
    answers = by_id(draft_for(catalog, jobs, profile, now))
    assert answers["availability_extended"]["value"] is None and "different choices" in answers["availability_extended"]["reason"]
    assert answers["project"]["value"] is None


@pytest.mark.parametrize("key", ["sponsorship", "authorization"])
def test_reworded_authorization_is_never_filled(catalog, jobs, profile, now, key):
    question = dict(catalog["questions"][key], text=catalog["questions"][key]["text"].replace("?", " today?"))
    catalog["questions"]["other"] = question
    job = dict(jobs["northstar-backend"], form=["other"])
    draft = workflow.prepare_application(catalog, "northstar", job, profile, RESUME, now)
    assert by_id(draft)["other"]["value"] is None


@pytest.mark.parametrize("days,stale", [(0, False), (10, False), (89, True), (90, True)])
def test_ninety_days_or_new_term(days, stale):
    # Nov 30 is 70 days after the Sep 21 term start, so 89 days also crosses a term.
    moment = datetime(2026, 11, 30, tzinfo=timezone.utc)
    assert bool(workflow.stale_reason((moment - timedelta(days=days)).isoformat(), moment)) is stale


def test_ninety_day_rule_alone():
    moment = datetime(2026, 12, 20, tzinfo=timezone.utc)
    start = datetime(2026, 9, 21, tzinfo=timezone.utc)
    assert workflow.stale_reason(start.isoformat(), start + timedelta(days=89, hours=23)) is None
    assert "90 or more days" in workflow.stale_reason(start.isoformat(), start + timedelta(days=90))
    assert workflow.stale_reason(start.isoformat(), moment)


def test_new_term_rule_alone():
    confirmed = datetime(2027, 1, 3, 23, 59, tzinfo=timezone.utc)
    assert "new term" in workflow.stale_reason(confirmed.isoformat(), datetime(2027, 1, 4, tzinfo=timezone.utc))
    assert workflow.stale_reason(confirmed.isoformat(), confirmed + timedelta(seconds=30)) is None


def test_term_start_before_first_term_of_year():
    assert workflow.term_start(datetime(2027, 1, 2, tzinfo=timezone.utc)) == datetime(2026, 9, 21, tzinfo=timezone.utc)


def test_stale_answers_need_an_answer_but_remember_the_last_value(catalog, jobs, profile, now):
    profile["confirmed"]["graduation"] = "2026-06-01T00:00:00+00:00"
    profile["answers"][3]["confirmed_at"] = "2026-06-01T00:00:00+00:00"
    answers = by_id(draft_for(catalog, jobs, profile, now))
    assert (answers["graduation"]["value"], answers["graduation"]["last_value"]) == (None, "June 2028")
    assert (answers["sponsorship"]["value"], answers["sponsorship"]["last_value"]) == (None, "Yes")


def test_unlabeled_sensitive_questions_are_recognized():
    assert workflow.topic({"text": "Will you need an H-1B?"}) == "Sponsorship"
    assert workflow.topic({"text": "Are you a lawful permanent resident?"}) == "Work authorization"
    assert workflow.topic({"text": "What is your gender?"}) == "Demographics"
    assert workflow.topic({"text": "What is your portfolio URL?"}) is None


def test_label_clears_once_the_student_answers(catalog, jobs, profile, now):
    answer = by_id(draft_for(catalog, jobs, profile, now))["project"]
    workflow.set_answer(answer, "Built an API.", now)
    assert workflow.label(answer) is None
    workflow.set_answer(answer, "  ", now)
    assert workflow.label(answer) == "Needs an answer"


def test_changing_a_filled_answer_is_counted(catalog, jobs, profile, now):
    draft = draft_for(catalog, jobs, profile, now)
    assert workflow.changed_prefills(draft) == 0
    workflow.set_answer(by_id(draft)["sponsorship"], "No", now)
    workflow.set_answer(by_id(draft)["project"], "New", now)
    assert workflow.changed_prefills(draft) == 1


def test_required_questions_block_and_optional_ones_do_not(catalog, jobs, profile, now):
    draft = draft_for(catalog, jobs, profile, now)
    assert workflow.remaining_review(draft) == [
        catalog["questions"]["availability_extended"]["text"], catalog["questions"]["project"]["text"]
    ]
    for key, value in {"availability_extended": "August", "project": "x"}.items():
        workflow.set_answer(by_id(draft)[key], value, now)
    assert workflow.remaining_review(draft) == []


def test_a_choice_that_is_not_on_the_form_blocks(catalog, jobs, profile, now):
    draft = draft_for(catalog, jobs, profile, now)
    by_id(draft)["sponsorship"]["value"] = "Maybe"
    assert by_id(draft)["sponsorship"]["text"] in workflow.remaining_review(draft)


def test_approved_answers_are_learned_except_demographics(catalog, jobs, profile, now):
    draft = draft_for(catalog, jobs, profile, now)
    workflow.set_answer(by_id(draft)["project"], "Built an API.", now)
    workflow.set_answer(by_id(draft)["demographics"], "Yes", now)
    workflow.set_answer(by_id(draft)["location"], "Seattle, WA", now)
    workflow.learn_answers(profile, draft, now)
    saved = {item["text"]: item for item in profile["answers"]}
    assert saved[catalog["questions"]["project"]["text"]]["origin"] == "application"
    assert saved[catalog["questions"]["demographics"]["text"]]["value"] == "No"
    assert profile["fields"]["location"] == "Seattle, WA"
    again = by_id(draft_for(catalog, jobs, profile, now))["project"]
    assert again["value"] == "Built an API." and "earlier application" in again["why"]


def test_unchanged_prefill_is_not_reconfirmed_by_approval(catalog, jobs, profile, now):
    before = [dict(item) for item in profile["answers"]]
    workflow.learn_answers(profile, draft_for(catalog, jobs, profile, now), now)
    assert profile["answers"] == before


def test_profile_edits_keep_what_was_typed_on_the_form(catalog, jobs, profile, now):
    draft = draft_for(catalog, jobs, profile, now)
    draft["base_resume"] = "1"
    workflow.set_answer(by_id(draft)["project"], "Typed here.", now)
    profile["answers"][0]["value"] = "No"
    fresh = workflow.refresh_draft(catalog, jobs["northstar-backend"], profile, draft, now + timedelta(hours=1))
    assert by_id(fresh)["project"]["value"] == "Typed here." and by_id(fresh)["remote"]["value"] == "No"
    assert fresh["started_at"] == draft["started_at"] and fresh["base_resume"] == "1"


@pytest.mark.parametrize("seconds,delay,status", [
    (0, 12, "Pending"), (11, 12, "Pending"), (12, 12, "Confirmed"), (86399, None, "Pending"),
    (86400, None, "Not confirmed"), (200000, 12, "Confirmed"),
])
def test_delivery(now, seconds, delay, status):
    record = {"approved_at": now.isoformat(), "created_at": now.isoformat()}
    employer = {"confirmation_seconds": delay}
    assert workflow.delivery(record, employer, now + timedelta(seconds=seconds))["status"] == status


def test_unknown_employer_is_never_reported_as_confirmed(now):
    record = {"approved_at": now.isoformat(), "created_at": now.isoformat()}
    assert workflow.delivery(record, None, now + timedelta(days=2))["status"] == "Not confirmed"


def test_employer_stage_needs_confirmation(now):
    record = {"approved_at": now.isoformat()}
    employer = {"confirmation_seconds": 10, "stages": [{"after_hours": 0, "stage": "Received"}, {"after_hours": 20, "stage": "In review"}]}
    assert workflow.employer_stage(record, employer, now) is None
    assert workflow.employer_stage(record, employer, now + timedelta(minutes=1))[0] == "Received"
    assert workflow.employer_stage(record, employer, now + timedelta(hours=21))[0] == "In review"


def test_every_draft_records_the_behavior_version(catalog, jobs, profile, now):
    import matching

    assert draft_for(catalog, jobs, profile, now)["behavior_version"] == matching.BEHAVIORS["version"]


def test_a_listed_school_uses_its_own_registrar_calendar():
    from datetime import datetime, timezone

    spring = datetime(2027, 3, 30, tzinfo=timezone.utc)
    assert workflow.term_start(spring, "bruin@g.ucla.edu") == datetime(2027, 3, 29, tzinfo=timezone.utc)
    assert workflow.term_start(spring, "student@other.edu") == datetime(2027, 3, 29, tzinfo=timezone.utc)
    winter = datetime(2027, 1, 3, tzinfo=timezone.utc)
    assert workflow.term_start(winter, "bruin@ucla.edu") == datetime(2026, 9, 21, tzinfo=timezone.utc)
    assert workflow.term_start(datetime(2029, 1, 10, tzinfo=timezone.utc), "bruin@ucla.edu").year == 2029  # Past its list: general dates.


def test_a_listed_calendar_decides_freshness(monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setitem(workflow.SCHOOL_TERMS, "example.edu", ["2026-11-01"])
    confirmed = datetime(2026, 10, 25, tzinfo=timezone.utc).isoformat()
    moment = datetime(2026, 11, 2, tzinfo=timezone.utc)
    assert "new term" in workflow.stale_reason(confirmed, moment, "s@example.edu")
    assert workflow.stale_reason(confirmed, moment, "s@other.edu") is None
