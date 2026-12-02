"""Employer accounts, the student's data, and signing out."""

import json
from html import escape

import streamlit as st

import accounts
import plans
import workflow
from session import allowance, employers, now, persist, reset, site_url, state, store, workspace
from ui import day, heading


def render():
    current = state()
    account = current["account"]
    heading("Account", f"Signed in as {account['email']}")

    plan_section(account)
    invite_section(account)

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


def plan_section(account):
    current = allowance(refresh=True)
    st.subheader("Your plan")
    used = plans.applications_in_window(state()["applications"], now())
    if current["plan"] == "pilot":
        st.caption(
            f"BrightSwipe is free during the pilot. Applications aren’t capped, and résumé tailoring covers "
            f"{current['tailoring']} roles every 30 days."
        )
        return
    cap = current["applications"]
    tailoring = f"{current['tailoring']} roles" if current["tailoring"] else "not included"
    st.html(
        f'<div class="app"><h2>{escape(current["name"])}</h2><p>{used} of {cap} applications used in the last 30 days. '
        f'Résumé tailoring: {escape(tailoring)}'
        + (f', including {current["bonus"]} from invites' if current["bonus"] else "") + ".</p></div>"
    )
    subscription = current["subscription"] or {}
    if current["plan"] == "pro":
        if subscription.get("current_period_end"):
            st.caption(f"Renews or ends {day(workflow.parse_time(subscription['current_period_end']))}.")
        if subscription.get("stripe_customer_id") and plans.checkout_ready():
            try:
                st.link_button("Manage billing", plans.portal_url(subscription["stripe_customer_id"], site_url()))
            except plans.BillingError:
                st.caption("Billing can’t be reached right now. Try again shortly.")
        return
    pro = plans.PLANS["pro"]
    price = accounts.environ.get("BRIGHTSWIPE_PRO_PRICE")
    st.caption(
        f"Pro raises the cap to {pro['applications']} applications every 30 days and adds résumé tailoring for "
        f"{pro['tailoring']} roles" + (f", for {price}" if price else "") + "."
    )
    if not plans.checkout_ready():
        st.caption("Upgrading isn’t available here yet.")
        return
    if st.button("Upgrade to Pro", type="primary"):
        try:
            state()["checkout"] = plans.checkout_url(account, site_url())
        except plans.BillingError:
            st.error("BrightSwipe couldn’t open checkout. Try again shortly.")
    if state().get("checkout"):
        st.link_button("Continue to secure checkout", state()["checkout"], type="primary")


def invite_section(account):
    st.subheader("Invite classmates")
    try:
        code = store().referral_code()
    except accounts.AccountError:
        st.caption("Your invite link can’t be loaded right now.")
        return
    counts = allowance()["referrals"]
    st.caption(
        f"When a classmate signs up with your link and approves their first application, you both get "
        f"{plans.REFERRAL_BONUS} more résumé tailorings every 30 days (up to {plans.MAX_REFERRALS} classmates)."
    )
    st.code(f"{site_url()}/?ref={code}", language=None)
    if counts["invited"] or counts["completed"]:
        st.caption(f"{counts['invited']} invited, {counts['completed']} finished a first application.")


def employer_account(employer_id, record):
    name = employers()[employer_id]["name"] if employer_id in employers() else employer_id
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
