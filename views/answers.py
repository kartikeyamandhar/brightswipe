"""Step 2: every question, with one of two labels."""

from html import escape

import streamlit as st

import workflow
from session import drafts, open_job, go, now, persist, state, workspace
from ui import employer_line, heading, label_tag, question_input, steps


def render():
    current = state()
    draft = drafts().get(current["job"])
    if not draft:
        go("feed")
    employer, job = open_job(draft["job_id"])
    heading(job["title"], employer_line(employer, job))
    steps(1)
    if job.get("form_source") == "standard":
        st.caption(
            f"{employer['name']} posts on Ashby, which doesn’t publish its application questions, so these are BrightSwipe’s "
            "standard questions. The employer’s real form may ask more."
        )

    answers = [item for item in draft["answers"] if item["id"] != "email"]
    sensitive = [item for item in answers if item.get("sensitive")]
    others = [item for item in answers if not item.get("sensitive")]
    # Sections follow how the application was prepared, so questions don't jump as they're answered.
    needs = [item for item in others if item["reason"]]
    saved = [item for item in others if not item["reason"]]
    tally = {name: sum(1 for item in answers if workflow.label(item) == name) for name in (workflow.SAVED, workflow.NEEDS)}
    left = len(workflow.remaining_review(draft))
    st.html(
        f'<p class="tally">{label_tag(workflow.SAVED)} <b>{tally[workflow.SAVED]}</b> '
        f'{label_tag(workflow.NEEDS)} <b>{tally[workflow.NEEDS]}</b>'
        f'<span>{"Everything required is answered." if not left else f"{left} required {plural(left)} left."}</span></p>'
    )
    if needs:
        st.subheader("Questions for you")
        for item in needs:
            question(draft, item)
    if sensitive:
        st.subheader("Work authorization, sponsorship, and self-identification")
        st.caption("Always shown, even when you’ve answered before. BrightSwipe never guesses these.")
        for item in sensitive:
            question(draft, item)
    if saved:
        with st.expander(f"Saved answers BrightSwipe filled in ({len(saved)})"):
            st.caption("You don’t need to check these again, but you can change any of them for this application.")
            for item in saved:
                question(draft, item)
    candidate_account(draft, employer)

    missing = []
    with st.container(key="step-actions", horizontal=True):
        if st.button("See the full application", type="primary"):
            missing = workflow.remaining_review(draft)
            if not account_ready(draft):
                missing.append(f"Candidate account at {employer['name']}")
            if not missing:
                draft["step"] = "approve"
                persist()
                go("approve")
        if st.button("Back to résumé", type="tertiary"):
            draft["step"] = "tailor"
            persist()
            go("tailor")
        if st.button("Edit my profile", type="tertiary"):
            persist()
            current["profile_return"] = "answers"
            go("profile")
    if missing:
        st.error("These still need you:\n\n" + "\n".join(f"- {text}" for text in missing))


def plural(count):
    return "question" if count == 1 else "questions"


def question(draft, item):
    """One question: its label, why, and the input."""
    prefix = f"answer:{state().get('profile_revision', 0)}:{draft['job_id']}:{item['id']}"
    key = f"{prefix}:{state().get('answer_revision', 0)}"
    label = workflow.label(item)
    optional = "" if item.get("required", True) else " (optional)"
    note = item["why"] if label == workflow.SAVED else (item["reason"] or "You cleared the saved answer.")
    if label is None:
        note = "You answered this for this application."

    def changed():
        workflow.set_answer(item, st.session_state[key], now())
        persist()

    with st.container(key=f"q:{draft['job_id']}:{item['id']}", border=True):
        st.html(
            f'<div class="q"><h3>{escape(item["text"])}{optional}</h3>{label_tag(label)}<p>{escape(note)}</p></div>'
        )
        if item.get("last_value") and workflow.is_blank(item):
            if st.button(f"Still correct: {item['last_value']}", key=f"{prefix}:still"):
                workflow.set_answer(item, item["last_value"], now())
                state()["answer_revision"] = state().get("answer_revision", 0) + 1
                persist()
                st.rerun()
        question_input(item, item["value"], key, on_change=changed, collapsed=True)


def account_ready(draft):
    record = workspace()["employer_accounts"].get(draft["employer_id"])
    return bool(record and record["status"] == "active")


def candidate_account(draft, employer):
    """Set up or link the Workday candidate account, with consent, once per employer."""
    records = workspace()["employer_accounts"]
    record = records.get(employer["id"])
    st.subheader(f"Your candidate account at {employer['name']}")
    if record and record["status"] == "active":
        st.caption("Connected with your application email. You can disconnect it from Account at any time.")
        return
    with st.container(border=True, key="candidate-account"):
        if record and record["status"] == "waiting":
            st.html(
                f'<div class="q"><h3>Confirm your email with {escape(employer["name"])}</h3>'
                f'<p>The employer sends a verification email to {escape(record["email"])}. You confirm it yourself; '
                'BrightSwipe never reads your inbox. This email is simulated.</p></div>'
            )
            if st.button("I confirmed the email", key=f"verify:{employer['id']}", type="primary"):
                record.update(status="active", connected_at=now().isoformat())
                persist()
                st.rerun()
            return
        mode = st.radio(
            f"This is your first application to {employer['name']}. How should BrightSwipe connect?",
            ["create", "link"], format_func={
                "create": "Set up a candidate account for me", "link": "Link the account I already have",
            }.get, key=f"account-mode:{employer['id']}",
        )
        consent = st.checkbox(
            f"I agree to BrightSwipe {'creating' if mode == 'create' else 'linking'} a candidate account at "
            f"{employer['name']} with my application email. No password is stored.",
            key=f"account-consent:{employer['id']}",
        )
        if st.button("Connect", key=f"connect:{employer['id']}", disabled=not consent):
            records[employer["id"]] = {
                "status": "waiting", "mode": mode, "email": draft["email"], "consented_at": now().isoformat(),
            }
            persist()
            st.rerun()
