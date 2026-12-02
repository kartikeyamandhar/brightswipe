"""Home and sign-in."""

from re import fullmatch

import streamlit as st

import accounts
import demo
from session import check_enabled, demo_enabled, go, load_account, reset, state, store
from ui import heading


PLAIN = (
    "Swipe to prepare. Approve to send.",
    "BrightSwipe finds software engineering internships and new-grad roles that fit your résumé, reuses the answers "
    "you’ve already given, and shows you the whole application before you approve it.",
    "Nothing goes out without you",
    "A right swipe only prepares. You see the exact résumé and every answer, and an application counts as sent only "
    "when the employer confirms it.",
)
CHECKED = (
    "Use any AI. Send only what’s true.",
    "BrightSwipe finds roles that fit your résumé, reuses the answers you’ve already given, and checks what your AI "
    "wrote against your real experience. You see the whole application before you approve it.",
    "Check what your AI wrote",
    "Paste it in. Each line comes back supported, needing your word, or not supported, next to the line of your résumé "
    "it came from. Nothing is sent until you approve it.",
)


def render():
    title, promise, last_title, last_text = CHECKED if check_enabled() else PLAIN
    with st.container(key="hero"):
        copy, scene = st.columns([1.15, 1], vertical_alignment="center", gap="large")
        with copy:
            st.html(
                f'<div class="hero-copy"><h1>{title}</h1><p>{promise}</p></div>'
            )
            with st.container(key="hero-actions", horizontal=True):
                if accounts.configured() and st.button("Sign in with email", type="primary"):
                    go("sign-in")
                if demo_enabled() and st.button(
                    "Try the sample account", type="secondary" if accounts.configured() else "primary"
                ):
                    demo.start()
                    st.rerun()
                if check_enabled() and st.button("Try to sneak a lie past it", type="tertiary"):
                    go("challenge")
        scene.html(
            '<div class="hero-scene" role="img" aria-label="Example: a Backend Engineering Intern role with a 94 percent '
            'match, and its application with one saved answer and one that needs an answer">'
            '<div class="hero-card"><div class="score"><b>94</b><span>% match</span></div>'
            '<strong>Backend Engineering Intern</strong><span>Example employer</span>'
            '<span class="sponsor yes"><b>Stated:</b> may sponsor</span></div>'
            '<div class="hero-slip"><p>Your application</p>'
            '<div><span>Work authorization</span><span class="tag saved">Saved answer</span></div>'
            '<div><span>Project experience</span><span class="tag needs">Needs an answer</span></div></div></div>'
        )
    st.html(
        '<section class="promises">'
        '<article><h2>More time for interview prep</h2><p>Answer a question once. When another form asks it in the same '
        'words, BrightSwipe fills it in and tells you where the answer came from.</p></article>'
        '<article><h2>See sponsorship before applying</h2><p>Each role shows what the posting and public records say. '
        'Roles that won’t sponsor say so next to the score and rank lower.</p></article>'
        f'<article><h2>{last_title}</h2><p>{last_text}</p></article></section>'
    )
    st.caption(
        "This is a prototype for user testing. Signed-in students see real roles from employers’ public Greenhouse and "
        "Ashby job boards; the sample account uses fictional ones. Sending and employer confirmations are simulated, and "
        "no real application is sent."
    )


def sign_in():
    current = state()
    heading("Sign in to BrightSwipe", "We’ll email you a link. Your profile and applications will be here when you return.")
    if current.get("notice"):
        st.warning(current.pop("notice"))
    if not accounts.configured():
        st.info("Email sign-in isn’t set up here. You can still try the sample account.")
        if st.button("Try the sample account", type="primary"):
            demo.start()
            st.rerun()
        return

    with st.form("request-link"):
        email = st.text_input("University email" if accounts.environ.get("BRIGHTSWIPE_EMAIL_DOMAINS") else "Email address").strip()
        requested = st.form_submit_button("Email me a sign-in link", type="primary")
    if requested:
        valid, message = accounts.allowed_email(email)
        if not valid:
            st.error(message)
            return
        try:
            accounts.send_link(email)
        except accounts.AccountError as error:
            st.error(
                "Wait a minute before requesting another link." if error.status == 429
                else "BrightSwipe couldn’t send a link. Try again shortly."
            )
            return
        current["link_email"] = email

    if current.get("link_email"):
        st.success(f"Check {current['link_email']} for a sign-in link. Open it in this browser to continue.")
        with st.form("enter-code"):
            code = st.text_input("Email shows a six-digit code? Enter it here and skip the link.", max_chars=10).strip()
            submitted = st.form_submit_button("Sign in with code")
        if submitted:
            if not fullmatch(r"\d{6,10}", code):
                st.error("Enter the code exactly as it appears in the email.")
                return
            try:
                account = accounts.verify_code(current["link_email"], code)
            except accounts.AccountError:
                st.error("That code didn’t work. It may have expired. Request a new link above.")
                return
            try:
                open_account(account)
            except accounts.AccountError:
                reset("sign-in", restore_tried=True)
                state()["notice"] = "You’re verified, but BrightSwipe couldn’t load your account. Request a new link in a moment."
            st.rerun()


def open_account(account):
    """Start a clean session for this student and load their saved work.

    A new student who arrived through an invite link is credited to the classmate who sent it.
    """
    from urllib.parse import unquote

    ref = state().get("ref") or unquote(st.context.cookies.get("bs_ref", ""))
    reset("feed", keep_session=True, restore_tried=True)
    load_account(account)
    if not state()["workspace"]["profile"]:
        state()["page"] = "profile"
        if ref and not state()["applications"]:
            try:
                store().claim_referral(ref)
            except accounts.AccountError:
                pass
