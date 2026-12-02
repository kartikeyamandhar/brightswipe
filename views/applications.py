"""Every application, where it stands, and what was sent."""

from html import escape

import streamlit as st

import accounts
import workflow
from session import employer_of, go, load_applications, now, profile, state, store
from ui import day, heading, status_tag, when
from views.receipt import contents, feedback, status_panel


def render():
    current = state()
    heading("My applications", "What you approved, whether the employer confirmed it, and any updates they’ve shared.")
    try:
        records = load_applications()
    except accounts.AccountError:
        st.error("BrightSwipe couldn’t load your applications. Try again in a moment.")
        st.button("Reload")
        return
    if current["account"].get("demo") and any(
        workflow.delivery(row, employer_of(row["job_id"]), now())["status"] != "Not confirmed" for row in records
    ):
        with st.container(key="clock", horizontal=True, vertical_alignment="center"):
            st.caption("Simulation control: employer confirmations and updates depend on time passing.")
            if st.button("Skip ahead 24 hours", type="tertiary"):
                current["clock_offset"] += 24 * 60 * 60
                st.rerun()
    if not records:
        st.info("Applications appear here after you approve them.")
        if st.button("Find a role" if profile() else "Set up my profile", type="primary"):
            go("feed" if profile() else "profile")
        return
    for record in records:
        application(record)


def application(record):
    employer = employer_of(record["job_id"])
    state_now = workflow.delivery(record, employer, now())
    stage = workflow.employer_stage(record, employer, now())
    update = (
        f"{escape(stage[0])}. Last update from {escape(record['employer_name'])} on {when(stage[1])}."
        if stage else "Waiting for the employer to confirm." if state_now["status"] == "Pending"
        else "No confirmation after 24 hours. Apply on the employer’s site before the deadline."
    )
    with st.container(key=f"app:{record['id']}"):
        summary, tracking = st.columns([3.4, 1.4], vertical_alignment="top")
        summary.html(
            f'<div class="app"><h2>{escape(record["job_title"])}</h2>'
            f'<p class="where">{escape(record["employer_name"])}, approved '
            f'{day(workflow.parse_time(record.get("approved_at") or record["created_at"]))}</p>'
            f'<p>{status_tag(state_now["status"])} {update}</p></div>'
        )
        statuses = [None, *accounts.STATUSES]
        chosen = tracking.selectbox(
            "Your own status", statuses, index=statuses.index(record.get("tracking_status")),
            format_func=lambda option: option or "Not set", key=f"track:{record['id']}",
        )
        if chosen != record.get("tracking_status"):
            try:
                store().update_application(record["id"], tracking_status=chosen)
                record["tracking_status"] = chosen
            except accounts.AccountError:
                tracking.error("BrightSwipe couldn’t save this. Try again.")
        with st.expander("Receipt and feedback"):
            status_panel(record)
            contents(record)
            feedback(record)
