"""Résumés, details, and saved answers. The student confirms everything once."""

from pathlib import Path
from re import fullmatch
from uuid import uuid4

import streamlit as st

import matching
import workflow
from cloud_upload import hosted_uploads
from resume import ResumeError, contact, digest, read_lines
from session import (
    CATALOG, MAX_RESUMES, catalog, jobs, ON_VERCEL, QUESTIONS, RESUME_LIMIT_MB, drafts, go, now, persist, profile,
    state, workspace,
)
from ui import day, heading, question_input

FIELDS = CATALOG["profile_fields"]


def render():
    current = state()
    existing = profile()
    prefix = f"profile:{current.get('profile_visit', 0)}"
    if existing:
        heading("Your profile", "What BrightSwipe uses to score roles and fill applications.")
    else:
        heading("Set up your profile once", "Start with your résumé. BrightSwipe reads it and suggests your details, and you confirm them.")

    st.subheader("Résumés")
    st.caption(
        f"Up to {MAX_RESUMES} PDF, DOCX, or TXT files, {RESUME_LIMIT_MB} MB each. Label each one by the kind of role it’s for."
    )
    resumes, problems = resume_section(existing, prefix)
    prefill(resumes, existing, prefix)

    st.subheader("Contact and education")
    fields, reconfirmed = detail_section(existing, prefix)

    st.subheader("Common application questions")
    st.caption("Reused only when a form asks the same question, word for word, with the same choices.")
    answers = common_section(existing, prefix, reconfirmed)

    learned = learned_section(existing, prefix)

    st.subheader("Questions you see often")
    st.caption("Copy the wording exactly. For single-choice questions, enter every choice as the form shows it.")
    custom = custom_section(existing, prefix)

    destination = current.get("profile_return", "feed")
    with st.container(key="step-actions", horizontal=True):
        save = st.button(
            "Save and return to application" if destination == "answers" else "Save and see roles",
            type="primary", disabled=problems,
        )
        if existing and st.button("Cancel", type="tertiary"):
            close(prefix)
            go(destination)
    if not save:
        return
    everything = answers + learned + custom
    error = check(fields, resumes, custom, everything)
    if error:
        st.error(error)
        return
    moment = now().isoformat()
    before = existing or {"fields": {}, "confirmed": {}}
    confirmed = {
        key: before["confirmed"].get(key) if fields[key] == before["fields"].get(key) and key not in reconfirmed
        and before["confirmed"].get(key) else moment
        for key in fields if key != "email"
    }
    drafts_before = dict(drafts())
    workspace()["profile"] = {"fields": fields, "confirmed": confirmed, "answers": everything, "resumes": resumes}
    update_drafts()
    if not persist(resumes_before=existing["resumes"] if existing else []):
        # Keep the last saved profile in charge, so trying again sends every change again.
        workspace()["profile"], workspace()["drafts"] = existing, drafts_before
        st.error("BrightSwipe couldn’t save your profile. Try again before you leave this page.")
        return
    current["profile_revision"] = current.get("profile_revision", 0) + 1
    close(prefix)
    go(destination)


def close(prefix):
    for key in [key for key in st.session_state if str(key).startswith((prefix, "profile:custom-count"))]:
        st.session_state.pop(key, None)
    state().pop("profile_return", None)


def update_drafts():
    """Carry profile edits into open drafts. A draft whose résumé was removed starts again."""
    ids = {item["id"] for item in profile()["resumes"]}
    for job_id, draft in list(drafts().items()):
        if draft["base_resume"] not in ids:
            drafts().pop(job_id)
            continue
        if job_id not in jobs():
            drafts().pop(job_id)
            continue
        _, job = jobs()[job_id]
        drafts()[job_id] = workflow.refresh_draft(catalog(), job, profile(), draft, now())
        if draft["step"] == "approve":
            drafts()[job_id]["step"] = "answers"


def read_upload(file):
    """Read a file once per upload and remember the result for this visit."""
    cache = state().setdefault("parsed", {})
    key = digest(file["content"])
    if key not in cache:
        try:
            cache[key] = read_lines(file["name"], file["content"]), None
        except ResumeError as error:
            cache[key] = None, str(error)
    return key, *cache[key]


def skills_note(lines):
    names = list(matching.resume_facts(lines)["named"])
    return f"BrightSwipe read {len(lines)} lines and found {matching.join_words(names[:10])}." if names else (
        f"BrightSwipe read {len(lines)} lines but found no skills it recognizes, so match scores will be low."
    )


def resume_section(existing, prefix):
    resumes, problems = [], False
    for item in existing["resumes"] if existing else []:
        with st.container(border=True, key=f"{prefix}:saved:{item['id']}"):
            label = st.text_input(f"Label for {item['name']}", value=item["label"], key=f"{prefix}:resume:{item['id']}").strip()
            st.caption(skills_note(item["lines"]))
            if not st.checkbox("Remove this résumé", key=f"{prefix}:remove:{item['id']}"):
                resumes.append({**item, "label": label})

    if ON_VERCEL:
        uploads = hosted_uploads(prefix, RESUME_LIMIT_MB, MAX_RESUMES - len(resumes))
    else:
        files = st.file_uploader(
            "Upload résumés", type=["pdf", "docx", "txt"], accept_multiple_files=True,
            key=f"{prefix}:uploads", max_upload_size=RESUME_LIMIT_MB, label_visibility="collapsed",
        )
        uploads = {file.file_id: {"name": file.name, "content": file.getvalue()} for file in files}
    ids = state().setdefault("upload_ids", {})
    for file_id, file in uploads.items():
        if len(resumes) >= MAX_RESUMES:
            st.error(f"Choose up to {MAX_RESUMES} résumés in total. Remove one to continue.")
            problems = True
            break
        sha, lines, error = read_upload(file)
        if error:
            st.error(f"{file['name']}: {error}")
            problems = True
            continue
        with st.container(border=True, key=f"{prefix}:new:{file_id}"):
            label = st.text_input(
                f"Label for {file['name']}", value=Path(file["name"]).stem[:60], key=f"{prefix}:upload:{file_id}"
            ).strip()
            st.caption(skills_note(lines))
        resumes.append({
            "id": ids.setdefault(file_id, str(uuid4())), "name": Path(file["name"]).name, "label": label,
            "content": file["content"], "sha256": sha, "lines": lines,
        })
    return resumes, problems


def prefill(resumes, existing, prefix):
    """Offer details from the first new résumé in empty fields. Nothing is saved until the student saves."""
    if existing or not resumes:
        return
    for key, value in contact(resumes[0]["lines"]).items():
        name = f"{prefix}:{key}"
        if key in FIELDS and not st.session_state.get(name) and name not in state().setdefault("offered", set()):
            st.session_state[name] = value
            state()["offered"].add(name)


def freshness_check(text, confirmed_at, key):
    """Show when a time-sensitive detail was confirmed and let the student reconfirm it."""
    if not confirmed_at:
        return False
    reason = workflow.stale_reason(confirmed_at, now(), ((profile() or {}).get("fields") or {}).get("email"))
    if reason:
        return st.checkbox(f"{text} is still correct. {reason}", key=key)
    st.caption(f"Confirmed {day(workflow.parse_time(confirmed_at))}. BrightSwipe asks again after {workflow.FRESH_DAYS} days or a new term.")
    return False


def detail_section(existing, prefix):
    saved = existing["fields"] if existing else {"email": state()["account"]["email"]}
    confirmed = existing["confirmed"] if existing else {}
    fields, reconfirmed = {}, set()
    columns = st.columns(2)
    for index, (key, label) in enumerate(FIELDS.items()):
        with columns[index % 2]:
            name = f"{prefix}:{key}"
            extra = {} if name in st.session_state else {"value": saved.get(key, "")}
            placeholder = {"graduation": "June 2028", "location": "Los Angeles, CA"}.get(key)
            fields[key] = st.text_input(
                label, key=name, disabled=key == "email", max_chars=200, placeholder=placeholder, **extra
            ).strip()
            if key == "email":
                fields[key] = state()["account"]["email"]
            if key in workflow.FRESH_FIELDS and fields[key] == saved.get(key):
                if freshness_check(label, confirmed.get(key), f"{prefix}:fresh:{key}"):
                    reconfirmed.add(key)
    return fields, reconfirmed


def common_section(existing, prefix, reconfirmed):
    saved = {workflow.question_signature(item): item for item in existing["answers"]} if existing else {}
    answers = []
    columns = st.columns(2)
    for index, key in enumerate(CATALOG["common_questions"]):
        question = QUESTIONS[key]
        prior = saved.get(workflow.question_signature(question), {})
        with columns[index % 2]:
            value = question_input(question, prior.get("value"), f"{prefix}:answer:{key}") or ""
            confirmed_at = prior.get("confirmed_at") if value == prior.get("value") else None
            if value and workflow.needs_freshness(question) and confirmed_at:
                if freshness_check("This", confirmed_at, f"{prefix}:fresh:{key}"):
                    confirmed_at = None
        answers.append({
            **question, "value": value, "origin": "profile",
            "confirmed_at": (confirmed_at or now().isoformat()) if value else None,
        })
    return answers


def learned_section(existing, prefix):
    """Answers approved on earlier applications, which the student can change or remove."""
    common = {workflow.question_signature(QUESTIONS[key]) for key in CATALOG["common_questions"]}
    learned = [
        item for item in (existing["answers"] if existing else [])
        if item.get("origin") == "application" and workflow.question_signature(item) not in common
    ]
    if not learned:
        return []
    st.subheader("Answers from earlier applications")
    st.caption("BrightSwipe saved these when you approved them. They’re reused only on an exact match.")
    kept = []
    for index, item in enumerate(learned):
        with st.container(border=True, key=f"{prefix}:learned-box:{index}"):
            value = question_input(item, item["value"], f"{prefix}:learned:{index}") or ""
            if st.checkbox("Remove this answer", key=f"{prefix}:learned-remove:{index}") or not value.strip():
                continue
        changed = value != item["value"]
        kept.append({**item, "value": value, "confirmed_at": now().isoformat() if changed else item["confirmed_at"]})
    return kept


def custom_section(existing, prefix):
    saved = [item for item in existing["answers"] if item.get("custom")] if existing else []
    count_key = "profile:custom-count"
    if count_key not in st.session_state:
        st.session_state[count_key] = len(saved)
    entries = []
    for index in range(st.session_state[count_key]):
        prior = saved[index] if index < len(saved) else {}
        key = f"{prefix}:custom:{index}"
        with st.container(border=True, key=f"{key}:box"):
            text = st.text_input("Question wording", value=prior.get("text", ""), key=f"{key}:text", max_chars=500).strip()
            kind = st.selectbox(
                "Answer format", ["text", "choice"], index=int(prior.get("type") == "choice"),
                format_func={"text": "Free text", "choice": "Single choice"}.get, key=f"{key}:type",
            )
            choices = []
            if kind == "choice":
                listed = st.text_area(
                    "Answer choices, one per line", value="\n".join(prior.get("choices", [])), key=f"{key}:choices"
                )
                choices = [line.strip() for line in listed.splitlines() if line.strip()]
            answer = st.text_input("Your answer", value=prior.get("value", ""), key=f"{key}:answer", max_chars=2000).strip()
            if st.checkbox("Remove this question", key=f"{key}:remove"):
                continue
        entry = {"text": text, "type": kind, "choices": choices, "value": answer, "custom": True, "origin": "profile"}
        same = prior and all(entry[name] == prior.get(name) for name in ("text", "type", "choices", "value"))
        entry["confirmed_at"] = prior["confirmed_at"] if same else now().isoformat()
        entries.append(entry)

    def add_row():
        st.session_state[count_key] += 1

    st.button("Add a question", on_click=add_row)
    return entries


def check(fields, resumes, custom, everything):
    labels = [item["label"].casefold() for item in resumes]
    signatures = [workflow.question_signature(item) for item in everything]
    missing = [FIELDS[key] for key, value in fields.items() if not value]
    if not resumes:
        return "Add at least one résumé."
    if not all(labels) or len(labels) != len(set(labels)):
        return "Give each résumé its own label."
    if missing:
        return f"Fill in: {', '.join(missing)}."
    if not fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", fields["email"]):
        return "Enter an email address such as student@example.com."
    from resume import parse_month

    if not parse_month(fields["graduation"]):
        return "Enter your graduation as a month and year, such as June 2028."
    if any(not entry["text"] or not entry["value"] for entry in custom):
        return "Finish each question you added, or remove it."
    for entry in custom:
        if entry["type"] == "choice" and (
            len(entry["choices"]) < 2 or len(set(entry["choices"])) != len(entry["choices"])
            or entry["value"] not in entry["choices"]
        ):
            return "For each single-choice question, enter at least two different choices and use one of them as your answer."
    if len(signatures) != len(set(signatures)):
        return "One of your questions is already saved above. Keep it in one place."
    return None
