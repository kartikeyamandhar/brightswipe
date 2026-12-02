"""BrightSwipe's Streamlit prototype: sign-in, navigation, and routing."""

from urllib.parse import unquote

import streamlit as st

st.set_page_config(page_title="BrightSwipe", page_icon="✦", layout="wide")

import accounts
import ui
from session import ROOT, check_enabled, go, load_account, reset, state
from views import (
    account, answers, applications, approve, challenge, check, feed, profile, receipt, tailor, welcome,
)

current = state()

# An invite link (?ref=CODE) is remembered in this browser until the student signs up.
# Returning from Stripe Checkout (?billing=done) refreshes the plan.
if st.query_params.get("ref"):
    current["ref"] = st.query_params["ref"][:16]
    del st.query_params["ref"]
if st.query_params.get("billing") == "done":
    del st.query_params["billing"]
    current.pop("allowance", None)
    current.pop("checkout", None)
    current["notice"] = "Thanks. Pro turns on as soon as Stripe confirms the payment, usually within a minute."


def keeper_data():
    signed_in = current.get("account")
    view = f"{current['page']}:{current.get('job', '')}"
    ref = current.get("ref")
    if signed_in and not signed_in.get("demo"):
        return {"view": view, "op": "keep", "access": signed_in["access_token"], "refresh": signed_in["refresh_token"], "ref": ref}
    return {"view": view, "op": "clear" if current.get("clear_session") else "none", "ref": ref}


# The cookies were read when this connection opened, so they are used once per session
# at most. After signing out they are stale and must not sign the student back in.
if not current.get("account") and not current.get("restore_tried"):
    current["restore_tried"] = True
    refresh_token = unquote(st.context.cookies.get("bs_refresh", ""))
    if refresh_token and accounts.configured():
        try:
            restored = accounts.restore_session(unquote(st.context.cookies.get("bs_access", "")), refresh_token)
            welcome.open_account(restored)
        except accounts.AccountError as error:
            # Keep the cookies on an outage; clear them only when the sign-in is no longer valid.
            reset("sign-in", restore_tried=True, clear_session=error.status in {400, 401, 403})
            state()["notice"] = (
                "Your sign-in expired. Request a new link." if error.status in {400, 401, 403}
                else "BrightSwipe couldn’t reach your account. Reload this page in a moment."
            )
        st.rerun()

if current.get("account") and not current["account"].get("demo"):
    try:
        current["account"] = accounts.refresh_session(current["account"])
    except accounts.AccountError as error:
        if error.status in {400, 401, 403}:
            reset("sign-in", restore_tried=True, clear_session=True)
            state()["notice"] = "Your sign-in expired. Request a new link."
            st.rerun()
elif not current.get("account") and current["page"] not in {"welcome", "sign-in", "challenge"}:
    go("welcome")
if current["page"] in {"check", "challenge"} and not check_enabled():
    go("feed" if current.get("account") else "welcome")

ui.styles()
with st.container(key="plumbing"):
    keeper = st.components.v2.component(
        "brightswipe_session", js=(ROOT / "session.js").read_text(encoding="utf-8")
    )(key="session", data=keeper_data(), on_session_change=lambda: None)
incoming = keeper.get("session")
if incoming:
    try:
        if incoming.get("error"):
            raise accounts.AccountError(401)
        welcome.open_account(accounts.verify_link(incoming.get("access_token"), incoming.get("refresh_token")))
    except accounts.AccountError:
        reset("sign-in", restore_tried=True)
        state()["notice"] = "That sign-in link has expired or was already used. Request a new one."
    st.rerun()

with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
    st.html('<div class="brand"><span class="mark" aria-hidden="true">✦</span>BrightSwipe</div>', width="content")
    if current.get("account"):
        with st.container(key="nav", horizontal=True, width="content"):
            sections = {"feed": "Roles", "check": "Check", "applications": "Applications", "profile": "Profile", "account": "Account"}
            if not check_enabled():
                sections.pop("check")
            active = {"tailor": "feed", "answers": "feed", "approve": "feed", "receipt": "applications", "challenge": "check"}.get(
                current["page"], current["page"]
            )
            for page, title in sections.items():
                if st.button(title, key=f"nav:{page}", type="primary" if active == page else "tertiary"):
                    if page in {"feed", "check"} and not current["workspace"]["profile"]:
                        page = "profile"
                    current.pop("profile_return", None)
                    go(page)

if current.get("account", {}).get("demo"):
    st.html(
        '<p class="demo-bar">Sample account for Jordan Lee, a fictional student. Refreshing this page resets it.</p>'
    )

if current.get("account") and current.get("notice") and current["page"] != "sign-in":
    st.warning(current.pop("notice"))

PAGES = {
    "welcome": welcome.render, "sign-in": welcome.sign_in, "profile": profile.render, "feed": feed.render,
    "tailor": tailor.render, "answers": answers.render, "approve": approve.render, "receipt": receipt.render,
    "applications": applications.render, "account": account.render, "check": check.render,
    "challenge": challenge.render,
}
PAGES.get(current["page"], welcome.render)()
