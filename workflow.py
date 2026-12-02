"""Application preparation, freshness, approval, and delivery status."""

import re
import unicodedata
from datetime import datetime, timedelta, timezone

from matching import BEHAVIORS

VERSION = BEHAVIORS["version"]
FRESH_DAYS = BEHAVIORS["packages"]["saved_answers"]["settings"]["fresh_days"]
TERMS = BEHAVIORS["packages"]["needs_answer"]["settings"]["terms"]
SCHOOL_TERMS = BEHAVIORS["packages"]["needs_answer"]["settings"].get("school_terms", {})
CONFIRM_WINDOW = timedelta(hours=24)
FRESH_FIELDS = {"graduation", "location"}
FRESH_TOPICS = {"Sponsorship", "Work authorization"}
SAVED, NEEDS = "Saved answer", "Needs an answer"


def wording(text):
    """Normalize spacing and required-field marks. Words, order, and punctuation must still match."""
    text = unicodedata.normalize("NFKC", text).replace("’", "'")
    return re.sub(r"\s+", " ", text).strip().rstrip("*").strip().casefold()


def question_signature(question):
    choices = tuple(wording(choice) for choice in question.get("choices") or [])
    return wording(question["text"]), question["type"], choices


def parse_time(text):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def school_calendar(email):
    """The registrar's term starts for this student's school, found by email domain, or None."""
    host = (email or "").rsplit("@", 1)[-1].casefold()
    for domain, dates in SCHOOL_TERMS.items():
        if host == domain or host.endswith("." + domain):
            return [datetime.fromisoformat(day).replace(tzinfo=timezone.utc) for day in dates]
    return None


def term_start(now, email=None):
    """The most recent term start on or before now.

    The student's school calendar is used while it covers now (up to a year past its last listed
    term); otherwise the general dates in behaviors.json.
    """
    listed = school_calendar(email)
    if listed and listed[0] <= now < listed[-1] + timedelta(days=365):
        return max(start for start in listed if start <= now)
    starts = [
        datetime(year, int(term[:2]), int(term[3:]), tzinfo=timezone.utc)
        for year in (now.year - 1, now.year) for term in TERMS
    ]
    return max(start for start in starts if start <= now)


def stale_reason(confirmed_at, now, email=None):
    """Why an answer must be reconfirmed, or None if it is still fresh."""
    if not confirmed_at:
        return "You haven’t confirmed this yet."
    confirmed = parse_time(confirmed_at)
    when = f"{confirmed:%b} {confirmed.day}, {confirmed.year}"
    if now - confirmed >= timedelta(days=FRESH_DAYS):
        return f"You last confirmed this on {when}, {FRESH_DAYS} or more days ago."
    if confirmed < term_start(now, email):
        return f"A new term has started since you confirmed this on {when}."
    return None


_TOPICS = (
    ("Sponsorship", re.compile(r"\bsponsor|\bvisa\b|\bh-?1b\b|\b(?:stem )?opt\b|\bcpt\b", re.I)),
    ("Work authorization", re.compile(
        r"\bauthoriz|\bauthoris|\beligible to work|\bright to work|\blegally\b.*\bwork|\bwork permit|\bcitizen|"
        r"\bpermanent resident|\bgreen card|\bimmigration|\bu\.?s\.? person\b|\bexport control", re.I)),
    ("Demographics", re.compile(
        r"\bveteran|\bdisabilit|\bgender|\brace\b|\bethnic|\bhispanic|\blatin[oax]\b|\bsexual orientation|"
        r"\bpronouns?\b|\btransgender|\blgbt", re.I)),
)
_DATED = re.compile(r"\bgraduat|\bdegree\b|\bcurrent(?:ly)? (?:city|location|live|based)|\bwhere do you (?:live|currently)", re.I)


def topic(question):
    """What makes a question sensitive. Employers' forms don't label these, so the wording decides too."""
    if question.get("sensitive"):
        return question["sensitive"]
    return next((name for name, pattern in _TOPICS if pattern.search(question["text"])), None)


def needs_freshness(question):
    return topic(question) in FRESH_TOPICS or bool(question.get("fresh")) or bool(_DATED.search(question["text"]))


def _when(confirmed_at):
    if not confirmed_at:
        return ""
    value = parse_time(confirmed_at)
    return f" on {value:%b} {value.day}, {value.year}"


def prepare_application(catalog, employer_id, job, profile, resume, now, *, started_at=None):
    """Fill only what the student already approved. Everything else needs an answer."""
    answers, email = [], profile["fields"].get("email")
    for key, label in catalog["profile_fields"].items():
        value = profile["fields"].get(key)
        confirmed_at = profile.get("confirmed", {}).get(key)
        reason = None
        if not value:
            reason = "Your profile has no answer for this."
        elif key in FRESH_FIELDS:
            reason = stale_reason(confirmed_at, now, email)
        answers.append({
            "id": key, "text": label, "type": "text", "required": True,
            "value": None if reason else value, "last_value": value if reason else None,
            "source": None if reason else "profile", "reason": reason,
            "why": None if reason else f"From your profile{_when(confirmed_at)}.",
        })

    for key in job["form"]:
        question = catalog["questions"][key]
        same_words = [record for record in profile["answers"] if wording(record["text"]) == wording(question["text"])]
        match = next(
            (record for record in same_words if question_signature(record) == question_signature(question)), None
        )
        value = match["value"] if match else None
        reason, last_value = None, None
        if value and needs_freshness(question):
            reason = stale_reason(match.get("confirmed_at"), now, email)
            if reason:
                last_value, value = value, None
        elif value:
            pass
        elif match:
            reason = "You haven’t saved an answer for this."
        elif any(record["type"] == question["type"] for record in same_words):
            reason = "Same question, but this form has different choices."
        elif same_words:
            reason = "Same question, but this form asks for a different kind of answer."
        else:
            reason = "This is a new question, or it’s worded differently from ones you’ve answered."
        why = None
        if value:
            origin = "on an earlier application" if match.get("origin") == "application" else "in your profile"
            why = f"You answered this exact question {origin}{_when(match.get('confirmed_at'))}."
        answers.append({
            **question, "id": key, "sensitive": topic(question), "value": value, "last_value": last_value,
            "source": "saved answer" if value else None, "reason": reason, "why": why,
        })

    for answer in answers:
        answer["prefilled"] = answer["value"]
        answer["confirmed_at"] = None
    return {
        "employer_id": employer_id, "job_id": job["id"], "job_title": job["title"],
        "email": profile["fields"]["email"], "resume": resume, "answers": answers,
        "started_at": started_at or now.isoformat(), "behavior_version": VERSION,
    }


def label(answer):
    """The only two labels the student sees. Once the student answers, neither applies."""
    if is_blank(answer):
        return NEEDS
    return None if answer["source"] == "student" else SAVED


def is_blank(answer):
    return not str(answer["value"] or "").strip()


def set_answer(answer, value, now):
    """Record what the student entered or reconfirmed."""
    value = (value or "").strip() or None
    if value != answer["value"]:
        answer["value"] = value
        answer["source"] = "student" if value else None
        answer["confirmed_at"] = now.isoformat() if value else None


def remaining_review(draft):
    return [
        answer["text"] for answer in draft["answers"]
        if (answer.get("required", True) and is_blank(answer))
        or (answer["type"] == "choice" and not is_blank(answer) and answer["value"] not in answer["choices"])
    ]


def sensitive_answers(draft):
    return [answer for answer in draft["answers"] if answer.get("sensitive")]


def changed_prefills(draft):
    """How many filled-in answers the student changed before approving."""
    return sum(1 for answer in draft["answers"] if answer["prefilled"] and answer["value"] != answer["prefilled"])


def learn_answers(profile, draft, now):
    """Save answers the student just approved, so exact repeats can be reused.

    Demographic answers are saved only when the student adds them to the profile.
    """
    for answer in draft["answers"]:
        if is_blank(answer):
            continue
        if answer["id"] in profile["fields"]:
            if answer["source"] == "student":
                profile["fields"][answer["id"]] = answer["value"]
                profile.setdefault("confirmed", {})[answer["id"]] = now.isoformat()
            continue
        if answer.get("sensitive") == "Demographics" or answer["source"] != "student":
            continue
        record = {
            "text": answer["text"], "type": answer["type"], "choices": list(answer.get("choices") or []),
            "value": answer["value"], "confirmed_at": now.isoformat(), "origin": "application",
        }
        if answer.get("sensitive"):
            record["sensitive"] = answer["sensitive"]
        signature = question_signature(answer)
        profile["answers"] = [item for item in profile["answers"] if question_signature(item) != signature]
        profile["answers"].append(record)


def refresh_draft(catalog, job, profile, draft, now):
    """Rebuild a draft after a profile edit, keeping what the student typed on this form."""
    fresh = prepare_application(
        catalog, draft["employer_id"], job, profile, draft["resume"], now, started_at=draft["started_at"]
    )
    previous = {answer["id"]: answer for answer in draft["answers"]}
    for answer in fresh["answers"]:
        prior = previous.get(answer["id"])
        if prior and prior["source"] == "student" and answer["id"] != "email":
            answer.update(value=prior["value"], source="student", confirmed_at=prior.get("confirmed_at"))
    return {**draft, **fresh}


def snapshot(draft):
    """Exactly what the student approved, in the form stored with the receipt."""
    resume = draft["resume"]
    return {
        "email": draft["email"],
        "resume": {
            "name": resume["name"], "label": resume["label"], "sha256": resume["sha256"],
            "tailored": bool(resume.get("job_id")), "edits": resume.get("edits", []),
            "lines": resume["lines"], "resume_id": resume.get("id"),
        },
        "answers": [
            {"text": answer["text"], "value": answer["value"], "label": label(answer) if not is_blank(answer) else None}
            for answer in draft["answers"] if answer["id"] != "email"
        ],
    }


def delivery(record, employer, now):
    """Pending until the employer confirms; after 24 hours with no confirmation, say so."""
    approved = parse_time(record.get("approved_at") or record["created_at"])
    if record.get("confirmed_at"):
        return {"status": "Confirmed", "at": parse_time(record["confirmed_at"])}
    delay = (employer or {}).get("confirmation_seconds")
    if delay is not None and now >= approved + timedelta(seconds=delay):
        return {"status": "Confirmed", "at": approved + timedelta(seconds=delay)}
    if now - approved >= CONFIRM_WINDOW:
        return {"status": "Not confirmed", "at": None}
    return {"status": "Pending", "at": None}


def employer_stage(record, employer, now):
    """The latest stage the (simulated) employer has shared, with its time."""
    state = delivery(record, employer, now)
    if state["status"] != "Confirmed":
        return None
    stages = [
        (item["stage"], state["at"] + timedelta(hours=item["after_hours"]))
        for item in (employer or {}).get("stages", [])
        if state["at"] + timedelta(hours=item["after_hours"]) <= now
    ]
    return stages[-1] if stages else None
