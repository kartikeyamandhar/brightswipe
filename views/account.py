"""Employer accounts, the student's data, and signing out."""

import json
from html import escape

import streamlit as st

import accounts
import workflow
from session import EMPLOYERS, now, persist, reset, state, store, workspace
from ui import day, heading


def render():
    current = state()
    account = current["account"]
    heading("Account", f"Signed in as {account['email']}")

    st.subheader("Employer accounts")
    records = workspace()["employer_accounts"]
    if not records:
        st.caption("When you first apply to an employer, BrightSwipe asks before setting up or linking a candidate account there. They’re all listed here.")
    for employer_id, record in list(records.items()):
        employer_account(employer_id, record)

    st.subheader("Your data")
    st.caption("Your résumé, profile, and answers are used only to score roles and prepare the applications you start. They aren’t shared with other employers or used to train models.")
    with st.container(horizontal=True):
        st.download_button(
            "Download my data", export(), file_name="brightswipe-data.json", mime="application/json"
        )
        if st.button("Delete my account and data"):
            current["deleting"] = True
        if st.button("Sign out", type="tertiary"):
            leave()
    if current.get("deleting"):
        delete()


def employer_account(employer_id, record):
    name = EMPLOYERS[employer_id]["name"] if employer_id in EMPLOYERS else employer_id
    text = {
        "active": f"Connected as {record['email']}", "waiting": "Waiting for you to confirm the verification email",
        "disconnected": "Disconnected. BrightSwipe will ask again before your next application here",
    }[record["status"]]
    since = workflow.parse_time(record.get("connected_at") or record["consented_at"])
    with st.container(key=f"employer:{employer_id}", horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="app"><h2>{escape(name)}</h2><p>{escape(text)}, {day(since)}.</p></div>', width="stretch")
        if record["status"] != "disconnected" and st.button("Disconnect", key=f"disconnect:{employer_id}"):
            record["status"] = "disconnected"
            persist()
            st.rerun()
        if st.button("Delete", key=f"forget:{employer_id}", type="tertiary"):
            workspace()["employer_accounts"].pop(employer_id)
            persist()
            st.toast(f"{name} account removed.")
            st.rerun()


def export():
    space = workspace()
    profile = dict(space["profile"] or {})
    profile["resumes"] = [
        {key: value for key, value in item.items() if key != "content"} for item in profile.get("resumes", [])
    ]
    data = {
        "exported_at": now().isoformat(), "email": state()["account"]["email"], "profile": profile,
        "drafts": space["drafts"], "skipped_roles": space["skipped"], "employer_accounts": space["employer_accounts"],
        "applications": state()["applications"] or [],
    }
    return json.dumps(data, indent=2, ensure_ascii=False, default=str)


def delete():
    with st.container(border=True):
        st.markdown("**This permanently deletes your profile, résumés, answers, and application history.** It can’t be undone. Applications employers already received aren’t withdrawn.")
        typed = st.text_input("Type DELETE to confirm")
        with st.container(horizontal=True):
            if st.button("Delete everything", type="primary", disabled=typed != "DELETE"):
                try:
                    store().delete_everything()
                except accounts.AccountError:
                    st.error("BrightSwipe couldn’t delete your account. Nothing was removed. Try again.")
                    return
                reset(restore_tried=True, clear_session=True)
                st.rerun()
            if st.button("Keep my account", type="tertiary"):
                state().pop("deleting")
                st.rerun()


def leave():
    account = state()["account"]
    if not account.get("demo"):
        try:
            accounts.sign_out(account)
        except accounts.AccountError:
            pass
    reset(restore_tried=True, clear_session=True)
    st.rerun()
