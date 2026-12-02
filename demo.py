"""A fictional sample student, kept in this browser session only."""

from datetime import timedelta
from uuid import uuid4

import workflow
from resume import contact, digest, read_lines
from session import QUESTIONS, ROOT, load_account, now, reset, state

EMAIL = "jordan.lee@example.edu"


def sample_resumes():
    resumes = []
    for label in ("Backend", "Full-stack"):
        name = f"Jordan-Lee-{label}.pdf"
        content = (ROOT / "sample_resumes" / name).read_bytes()
        resumes.append({
            "id": str(uuid4()), "name": name, "label": label, "content": content, "sha256": digest(content),
            "lines": read_lines(name, content),
        })
    return resumes


def sample_profile(moment):
    resumes = sample_resumes()
    details = contact(resumes[0]["lines"])
    recent = max(moment - timedelta(days=10), workflow.term_start(moment)).isoformat()
    old = (moment - timedelta(days=workflow.FRESH_DAYS + 30)).isoformat()
    answers = [
        {**QUESTIONS[key], "value": value, "confirmed_at": recent, "origin": "profile"}
        for key, value in {
            "remote": "Yes", "relocate": "Yes", "portfolio": "", "availability": "June", "language": "Python",
            "authorization": "Yes", "sponsorship": "Yes", "demographics": "No", "disability": "",
        }.items()
    ]
    return {
        "fields": {"email": EMAIL, **{key: details[key] for key in ("name", "phone", "school", "graduation", "location")}},
        "confirmed": {"name": recent, "phone": recent, "school": recent, "graduation": old, "location": recent},
        "answers": answers, "resumes": resumes,
    }


def start():
    reset("feed", restore_tried=True)
    state()["demo"] = {
        "workspace": {"profile": sample_profile(now()), "drafts": {}, "skipped": [], "employer_accounts": {}}
    }
    load_account({"id": str(uuid4()), "email": EMAIL, "demo": True})
