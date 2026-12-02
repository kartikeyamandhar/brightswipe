"""Step 3: the whole application, exactly as it will be sent, and the student's approval."""

from html import escape

import streamlit as st

import accounts
import workflow
from session import (
    applications_left, drafts, go, open_job, load_applications, now, persist, profile, resume_bytes, state, store,
)
from matching import is_open
from ui import answers_list, employer_line, heading, label_tag, paper, steps
from views.answers import account_ready


def render():
    current = state()
    draft = drafts().get(current["job"])
    if not draft:
        go("feed")
    employer, job = open_job(draft["job_id"])
    if workflow.remaining_review(draft) or not account_ready(draft):
        draft["step"] = "answers"
        go("answers")
    try:
        file = resume_bytes(draft)
    except ValueError:
        draft["step"] = "tailor"
        state()["notice"] = "BrightSwipe’s edits changed since you reviewed this résumé. Check them again before approving."
        go("tailor")
    heading("Check it, then approve", f"{job['title']} at {employer_line(employer, job)}")
    steps(2)

    sent = workflow.snapshot(draft)
    st.subheader("Résumé")
    resume = sent["resume"]
    detail = f"{len(resume['edits'])} accepted {'edit' if len(resume['edits']) == 1 else 'edits'}, made for this role only" if resume["tailored"] else "Your original file"
    st.html(f'<p class="file"><b>{escape(resume["name"])}</b><span>{detail}</span></p>')
    with st.expander("Read this résumé"):
        paper(resume["lines"])
    st.download_button(
        "Download the exact file", file, file_name=resume["name"], key=f"exact:{draft['job_id']}"
    )

    st.subheader("Answers")
    answers_list([{"text": "Application email", "value": sent["email"], "label": workflow.SAVED}, *sent["answers"]])

    st.subheader("Approve")
    checked = True
    sensitive = workflow.sensitive_answers(draft)
    if sensitive:
        rows = "".join(
            f'<li><span>{escape(item["text"])}</span><b>{escape(item["value"] or "Left blank")}</b></li>' for item in sensitive
        )
        st.html(f'<ul class="sensitive">{rows}</ul>')
        checked = st.checkbox(
            "These answers are correct for me today.", key=f"checked:{draft['job_id']}:{fingerprint(sensitive)}"
        )
    st.caption(f"Approving sends this application to {employer['name']} in the simulation. No real application is sent.")
    with st.container(key="step-actions", horizontal=True):
        if st.button("Approve and send", type="primary", disabled=not checked):
            submit(draft, employer, job)
        if st.button("Back to answers", type="tertiary"):
            draft["step"] = "answers"
            persist()
            go("answers")


def fingerprint(answers):
    """Changing an answer clears the confirmation that covered it."""
    import hashlib

    text = "\n".join(f"{item['id']}={item['value']}" for item in answers)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def submit(draft, employer, job):
    moment = now()
    if not is_open(job, moment.date()):
        st.error("This role closed while you were reviewing, so nothing was sent.")
        return
    if applications_left() == 0:
        st.error("You’ve reached your plan’s applications for the last 30 days, so nothing was sent. See Account for Pro.")
        return
    try:
        resume_bytes(draft)
    except ValueError:
        st.error("The tailored résumé changed since you reviewed it, so nothing was sent. Go back to the résumé step.")
        return
    details = {
        "approved_at": moment.isoformat(), "snapshot": workflow.snapshot(draft), "match_score": draft["match_score"],
        "prefilled_answers": sum(1 for item in draft["answers"] if item["prefilled"]),
        "changed_answers": workflow.changed_prefills(draft),
    }
    try:
        record, created = store().save_application(draft, employer["name"], details)
    except accounts.AccountError:
        st.error("BrightSwipe couldn’t confirm this was saved. Try again. Your draft is still here, and a role is never sent twice.")
        return
    if created:
        workflow.learn_answers(profile(), draft, moment)
        if not any(row["id"] != record["id"] for row in state()["applications"] or []):
            try:
                store().complete_referral(moment)  # A first application finishes an invite.
            except accounts.AccountError:
                pass
    drafts().pop(draft["job_id"], None)
    persist()
    try:
        load_applications()
    except accounts.AccountError:
        pass
    state()["receipt"] = {"id": record["id"], "record": record, "created": created}
    go("receipt")
