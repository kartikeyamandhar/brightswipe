"""After approval: pending until the employer confirms."""

from html import escape

import streamlit as st

import accounts
import workflow
from session import confirm_arrivals, employer_of, go, jobs, now, state, store
from ui import answers_list, heading, paper, status_tag, when


def render():
    current = state()
    saved = current.get("receipt")
    if not saved:
        go("applications")
    record = next((row for row in current["applications"] or [] if row["id"] == saved["id"]), saved["record"])
    heading("Application approved", f"{record['job_title']} at {record['employer_name']}")
    if not saved["created"]:
        st.info("You had already applied to this role, so nothing new was sent. This is your earlier application.")
    live_status(record["id"], record)
    contents(record)
    feedback(record)
    with st.container(key="step-actions", horizontal=True):
        if st.button("Back to roles", type="primary"):
            go("feed")
        if st.button("See all applications", type="tertiary"):
            go("applications")


@st.fragment(run_every=3)
def live_status(record_id, fallback):
    """Show the employer's confirmation when it arrives. Storage is contacted only on a change."""
    record = next((row for row in state()["applications"] or [] if row["id"] == record_id), fallback)
    arrived = workflow.delivery(record, employer_of(record["job_id"]), now())["status"] == "Confirmed"
    if arrived and not record.get("confirmed_at"):
        confirm_arrivals([record])
    status_panel(record)


def status_panel(record):
    employer = employer_of(record["job_id"])
    state_now = workflow.delivery(record, employer, now())
    name = escape(record["employer_name"])
    system = {"greenhouse": "Greenhouse", "ashby": "Ashby"}.get((employer or {}).get("source"), "Workday")
    if state_now["status"] == "Confirmed":
        text = f"{name} confirmed through {system} that it arrived on {when(state_now['at'])}."
    elif state_now["status"] == "Pending":
        text = f"Waiting for {name} to confirm through {system} that it arrived. It doesn’t count as sent until they do."
    else:
        posting = jobs().get(record["job_id"], (None, {}))[1].get("url")
        link = escape(posting or (employer or {}).get("apply_url", ""))
        sample = "" if (employer or {}).get("source") else " (sample address)"
        text = (
            f"{name} hasn’t confirmed this within 24 hours, so treat it as not received. "
            f"Apply on their site before the deadline: <b>{link}</b>{sample}."
        )
    st.html(
        f'<div class="receipt {state_now["status"].split()[0].lower()}">{status_tag(state_now["status"])}'
        f'<p>{text}</p><p class="number">Receipt {accounts.receipt_number(record)}</p></div>'
    )


def duration(record):
    if not record.get("started_at"):
        return None
    seconds = (workflow.parse_time(record["approved_at"]) - workflow.parse_time(record["started_at"])).total_seconds()
    minutes, rest = divmod(max(0, int(seconds)), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def contents(record):
    sent = record.get("snapshot")
    facts = [f"Approved {when(workflow.parse_time(record['approved_at']))}"] if record.get("approved_at") else []
    if duration(record):
        facts.append(f"{duration(record)} from start to approval")
    if record.get("behavior_version"):
        facts.append(f"prepared by BrightSwipe {record['behavior_version']}")
    st.caption(", ".join(facts) + ".")
    if not sent:
        st.caption("This application was saved before receipts kept a copy of what was sent.")
        return
    with st.expander("Exactly what was approved"):
        st.html(
            f'<p class="file"><b>{escape(sent["resume"]["name"])}</b><span>'
            f'{"Tailored for this role" if sent["resume"]["tailored"] else "Original file"}, '
            f'fingerprint {sent["resume"]["sha256"][:12]}</span></p>'
        )
        paper(sent["resume"]["lines"])
        answers_list([{"text": "Application email", "value": sent["email"], "label": workflow.SAVED}, *sent["answers"]])


def feedback(record):
    """Thumbs and a note, used for the student-rated quality metric."""
    st.markdown("**How was this application prepared?**")
    before = {"up": 1, "down": 0}.get(record.get("feedback"))
    vote = st.feedback("thumbs", default=before, key=f"vote:{record['id']}")
    if vote is None:
        return
    if vote != before:
        try:
            store().update_application(record["id"], feedback="up" if vote else "down")
        except accounts.AccountError:
            st.error("BrightSwipe couldn’t save your vote. Try again.")
            return
        record["feedback"] = "up" if vote else "down"
    with st.form(f"note:{record['id']}", border=False):
        note = st.text_area(
            "What should change? (optional)", value=record.get("feedback_note") or "", max_chars=2000,
            placeholder="Reused answers, the review, or the résumé edits",
        )
        if st.form_submit_button("Save note"):
            try:
                store().update_application(record["id"], feedback_note=note.strip() or None)
            except accounts.AccountError:
                st.error("BrightSwipe couldn’t save your note. Try again.")
            else:
                record["feedback_note"] = note.strip() or None
                st.toast("Note saved.")
