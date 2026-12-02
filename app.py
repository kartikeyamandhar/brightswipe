"""BrightSwipe's Streamlit prototype and application tracker."""

import json
import re
from datetime import datetime, timezone
from html import escape
from os import environ
from pathlib import Path

import streamlit as st

import accounts
from cloud_upload import hosted_uploads
from workflow import prepare_application, question_signature, remaining_review


ROOT = Path(__file__).resolve().parent
CATALOG = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
QUESTIONS = CATALOG["questions"]
EMPLOYERS = {item["id"]: item for item in CATALOG["employers"] if item["active"]}
STATE = "brightswipe"
ON_VERCEL = environ.get("VERCEL") == "1"
RESUME_LIMIT_MB = 3 if ON_VERCEL else 10

st.set_page_config(page_title="BrightSwipe", page_icon="✦", layout="wide")

job_card = st.components.v2.component(
    "brightswipe_job_card",
    html="""
    <article class="job-card" aria-label="Current job">
      <div class="top"><span data-field="employer"></span><span class="kind" data-field="kind"></span></div>
      <h2 data-field="title"></h2>
      <p class="location" data-field="location"></p>
      <div class="sponsorship"><span>Sponsorship</span><strong data-field="signal"></strong>
        <p data-field="detail"></p>
      </div>
    </article>
    """,
    css="""
    .job-card { box-sizing: border-box; touch-action: pan-y; user-select: none; cursor: grab;
      background: linear-gradient(112deg, #102e29, #1a4d40); color: #f0f7ef; border-radius: 1rem;
      padding: clamp(1rem, 4vw, 2rem); width: 100%; }
    .job-card:active { cursor: grabbing; }
    .top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: .5rem; color: #d2e7d9; font-size: .95rem; font-weight: 650; }
    .kind { border: 1px solid #6b937e; padding: .18rem .6rem; border-radius: 20rem; }
    h2 { margin: .8rem 0 .28rem; color: #f5fff6; font-size: clamp(1.5rem, 5vw, 2.35rem);
      line-height: 1.1; letter-spacing: -.04em; }
    p { margin: 0; }
    .location { color: #e3ede6; }
    .sponsorship { border-top: 1px solid #537562; margin-top: 1rem; padding-top: .8rem; }
    .sponsorship span { padding-right: .55rem; }
    .sponsorship strong { color: #bdeccf; }
    .sponsorship p { margin-top: .3rem; color: #d2e7d9; font-size: .9rem; }
    """,
    js=(ROOT / "swipe.js").read_text(encoding="utf-8"),
)

def new_state(page="welcome"):
    return {
        "page": page,
        "profile": None,
        "employer": None,
        "skipped": set(),
        "drafts": {},
        "completed": set(),
    }


if STATE not in st.session_state:
    st.session_state[STATE] = new_state()
state = st.session_state[STATE]


def go(page):
    if page == "profile" and state["page"] != "profile":
        state["profile_visit"] = state.get("profile_visit", 0) + 1
    state["page"] = page
    st.rerun()


def sign_in():
    heading("Sign in to BrightSwipe", "We’ll email you a secure sign-in link. Your application history will be waiting when you return.")
    if not accounts.configured():
        st.info("Email sign-in is being set up. Please try again later.")
        return

    with st.form("request-link"):
        email = st.text_input("Email address").strip()
        requested = st.form_submit_button("Email me a sign-in link", type="primary")
    if requested:
        if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            st.error("Enter a valid email address.")
            return
        try:
            accounts.send_link(email)
        except accounts.AccountError as error:
            st.error("Please wait before requesting another link." if error.status == 429 else "BrightSwipe could not request a link. Try again shortly.")
        else:
            st.success("If this address is eligible, a sign-in link is on its way. Check your email and open it.")


def heading(title, subtitle=""):
    st.html(
        f'<div class="page-head"><h1>{escape(title)}</h1>'
        f'<p>{escape(subtitle)}</p></div>'
    )


def question_input(question, value, key, on_change=None):
    if question["type"] == "choice":
        choices = question["choices"]
        return st.selectbox(
            question["text"],
            choices,
            index=choices.index(value) if value in choices else None,
            placeholder="Choose an answer",
            key=key,
            on_change=on_change,
        )
    return st.text_input(
        question["text"], value=value or "", key=key, on_change=on_change
    )


def saved_answer(key, value):
    return {**QUESTIONS[key], "value": value}


def welcome():
    st.html(
        '<section class="hero"><div class="hero-copy"><p class="hero-kicker">Software engineering internships and early-career roles</p>'
        '<h1>Apply with<br>confidence.</h1>'
        '<p class="hero-description">Discover roles, reuse your saved answers, and review the full application before you approve it.</p></div>'
        '<div class="hero-example"><p>Example application</p><strong>Backend Engineering Intern</strong>'
        '<div><span>Work authorization</span><b>Saved answer</b></div>'
        '<div><span>Project experience</span><b>Needs an answer</b></div>'
        '</div></section>'
    )
    if st.button("Sign in with email", type="primary"):
        go("sign-in")
    left, right = st.columns(2)
    with left:
        st.html(
            '<article class="story"><h3>More time for interview prep</h3>'
            '<p>A student applying to several internships wants to reuse their details '
            'without retyping the same answers for each employer.</p></article>'
        )
    with right:
        st.html(
            '<article class="story"><h3>See sponsorship before applying</h3>'
            '<p>An international student wants to know what an employer says about '
            'sponsorship before spending time on an application.</p></article>'
        )


def custom_answers(existing, prefix):
    saved = [answer for answer in existing["answers"] if answer.get("custom")] if existing else []
    count_key = "profile:custom-count"
    if count_key not in st.session_state:
        st.session_state[count_key] = len(saved)
    entries = []
    for index in range(st.session_state[count_key]):
        prior = saved[index] if index < len(saved) else {}
        key = f"{prefix}:custom:{index}"
        with st.container(border=True):
            question = st.text_input("Question wording", value=prior.get("text", ""), key=f"{key}:text").strip()
            kind = st.selectbox(
                "Answer format", ["text", "choice"], index=int(prior.get("type") == "choice"),
                format_func={"text": "Free text", "choice": "Single choice"}.get, key=f"{key}:type"
            )
            choices = []
            if kind == "choice":
                choice_text = st.text_area(
                    "Answer choices, one per line", value="\n".join(prior.get("choices", [])), key=f"{key}:choices"
                )
                choices = [line.strip() for line in choice_text.splitlines() if line.strip()]
            answer = st.text_input("Your saved answer", value=prior.get("value", ""), key=f"{key}:answer").strip()
            if not st.checkbox("Remove this custom answer", key=f"{key}:remove"):
                entries.append({"text": question, "type": kind, "choices": choices, "value": answer, "custom": True})

    def add_row():
        st.session_state[count_key] += 1

    st.button("Add custom question", on_click=add_row)
    return entries


def update_drafts(profile_data):
    for key, previous in state["drafts"].items():
        partner = EMPLOYERS[previous["employer_id"]]
        job = next(item for item in partner["jobs"] if item["id"] == key)
        refreshed = prepare_application(CATALOG, partner["id"], job, profile_data, previous["resume"])
        previous_answers = {answer["id"]: answer for answer in previous["answers"]}
        for answer in refreshed["answers"]:
            prior = previous_answers[answer["id"]]
            if prior["source"] == "student":
                answer.update(value=prior["value"], source="student", confirmed=prior.get("confirmed", False))
            elif answer.get("requires_confirmation") and answer["value"] == prior["value"]:
                answer["confirmed"] = prior.get("confirmed", False)
        state["drafts"][key] = refreshed


def profile():
    existing = state["profile"]
    prefix = f"profile:{state.get('profile_visit', 0)}"
    fields = existing["fields"] if existing else {"email": state["account"]["email"]}
    previous_answers = {
        question_signature(answer): answer["value"]
        for answer in existing["answers"] if not answer.get("custom")
    } if existing else {}
    heading("Your application profile", "Save the details and answers you want BrightSwipe to reuse in this session.")
    st.subheader("Contact and education")
    draft_fields = {}
    for key, label in CATALOG["profile_fields"].items():
        draft_fields[key] = st.text_input(
            label, value=fields.get(key, ""), key=f"{prefix}:{key}", disabled=key == "email"
        ).strip()
    st.subheader("Common application questions")
    st.caption("Saved answers can be reused when the application question and answer choices match exactly.")
    answers = []
    for key in CATALOG["common_questions"]:
        question = QUESTIONS[key]
        value = question_input(question, previous_answers.get(question_signature(question)), f"{prefix}:answer:{key}")
        answers.append(saved_answer(key, value))

    st.subheader("Custom questions")
    st.caption("Add a question you see often. Copy the wording exactly. For single-choice questions, enter all choices in the order shown on the form.")
    custom = custom_answers(existing, prefix)

    st.subheader("Résumés")
    st.caption(f"Add one to five PDF, DOCX, or TXT files, up to {RESUME_LIMIT_MB} MB each. Use a distinct label for each résumé.")
    resumes = []
    for index, resume in enumerate(existing["resumes"] if existing else []):
        with st.container(border=True):
            st.text(resume["name"])
            label = st.text_input("Résumé label", value=resume["label"], key=f"{prefix}:resume:{index}").strip()
            if not st.checkbox("Remove this résumé", key=f"{prefix}:remove:{index}"):
                resumes.append({**resume, "label": label})

    if ON_VERCEL:
        uploads = hosted_uploads(prefix, RESUME_LIMIT_MB, 5 - len(resumes))
    else:
        files = st.file_uploader(
            "Upload résumés", type=["pdf", "docx", "txt"], accept_multiple_files=True,
            key=f"{prefix}:uploads", max_upload_size=RESUME_LIMIT_MB,
        )
        uploads = {file.file_id: {"name": file.name, "content": file.getvalue()} for file in files}
    too_many = len(resumes) + len(uploads) > 5
    if too_many:
        st.error("Choose up to five résumés in total. Remove a saved file or deselect an upload.")
    else:
        for file_id, file in uploads.items():
            label = st.text_input(
                f"Label for {file['name']}", value=Path(file["name"]).stem, key=f"{prefix}:upload:{file_id}"
            ).strip()
            resumes.append({**file, "label": label})

    primary, secondary = st.columns(2)
    destination = state.get("profile_return", "directory")
    save_label = "Save and return to application" if destination == "review" else "Save and browse jobs"
    if primary.button(save_label, type="primary", disabled=too_many):
        labels = [resume["label"].casefold() for resume in resumes]
        signatures = [question_signature(answer) for answer in answers + custom]
        if not all(draft_fields.values()) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", draft_fields["email"]):
            st.error("Complete the contact and education fields and enter an email address such as student@example.com.")
        elif not resumes or any(not resume["content"] for resume in resumes):
            st.error("Add at least one résumé and remove any empty files.")
        elif not all(labels) or len(labels) != len(set(labels)):
            st.error("Give each résumé a distinct, non-empty label.")
        elif any(not entry["text"] or not entry["value"] for entry in custom):
            st.error("Enter the wording and your answer for each custom question, or remove the unfinished entry.")
        elif any(
            len(entry["choices"]) < 2 or len(set(entry["choices"])) != len(entry["choices"])
            or entry["value"] not in entry["choices"]
            for entry in custom if entry["type"] == "choice"
        ):
            st.error("For each single-choice question, enter at least two distinct choices and use one of them as your exact saved answer.")
        elif len(signatures) != len(set(signatures)):
            st.error("Save each exact question and set of answer choices only once.")
        else:
            state["profile"] = {"fields": draft_fields, "answers": answers + custom, "resumes": resumes}
            state["profile_revision"] = state.get("profile_revision", 0) + 1
            update_drafts(state["profile"])
            st.session_state.pop("profile:custom-count", None)
            st.session_state.pop(f"{prefix}:pending-uploads", None)
            state.pop("profile_return", None)
            go(destination)
    if secondary.button("Cancel profile edits" if existing else "Back to My Applications"):
        st.session_state.pop("profile:custom-count", None)
        st.session_state.pop(f"{prefix}:pending-uploads", None)
        state.pop("profile_return", None)
        go(destination if existing else "history")


def directory():
    heading("Partner employers", "Browse sample internships and entry-level software engineering roles.")
    columns = st.columns(2)
    for index, partner in enumerate(EMPLOYERS.values()):
        openings = sum(job["open"] for job in partner["jobs"])
        with columns[index % 2], st.container(border=True):
            color = "blue" if partner["color"] == "blue" else ""
            st.html(
                f'<div class="provider"><div class="monogram {color}" aria-hidden="true">{escape(partner["monogram"])}</div>'
                f'<div><h2>{escape(partner["name"])}</h2><p>{escape(partner["description"])}</p></div></div>'
            )
            st.caption(f"Simulated employer · {openings} open {'role' if openings == 1 else 'roles'}")
            if st.button(f"Browse {partner['name']}", key=f"browse:{partner['id']}", width="stretch"):
                state["employer"] = partner["id"]
                go("browse")


def browse():
    partner = EMPLOYERS[state["employer"]]
    active_jobs = [job for job in partner["jobs"] if job["open"]]
    completed = state["completed"]
    remaining = [
        (index, job) for index, job in enumerate(active_jobs, 1)
        if job["id"] not in state["skipped"] and job["id"] not in completed
    ]
    heading(partner["name"], "Simulated openings")
    if not remaining:
        st.info("You’ve reached the end of this employer’s job queue." if active_jobs else "This employer has no open roles in the demo.")
        if st.button("Back to partner employers", type="primary"):
            go("directory")
        return

    index, job = remaining[0]
    st.caption(f"Job {index} of {len(active_jobs)}")
    card = job_card(
        data={
            "employer": partner["name"],
            "title": job["title"],
            "location": job["location"],
            "kind": job["kind"],
            "signal": job["sponsorship"]["label"],
            "detail": job["sponsorship"]["detail"],
        },
        key=f"swipe:{job['id']}",
        on_action_change=lambda: None,
    )
    st.caption("Swipe left to skip or right to prepare an application. You can also use the buttons below.")
    with st.expander("Full job description"):
        st.write(job["description"])
    left, right = st.columns(2)
    skip = left.button("Skip", width="stretch")
    prepare = right.button("Prepare application", type="primary", width="stretch")
    action = card.get("action")
    if skip or action == "skip":
        state["skipped"].add(job["id"])
        state["drafts"].pop(job["id"], None)
        go("browse")
    if prepare or action == "prepare":
        state["job"] = job
        go("resume")


def select_resume():
    job = state["job"]
    resumes = state["profile"]["resumes"]
    heading("Choose a résumé", job["title"])
    st.write("Choose the version you want to include with this application.")
    chosen = st.radio(
        "Saved résumés", range(len(resumes)), index=None,
        format_func=lambda index: f"{resumes[index]['label']} · {resumes[index]['name']}",
        key=f"resume:choice:{job['id']}",
    )
    primary, secondary = st.columns(2)
    if primary.button("Continue to review", type="primary", disabled=chosen is None):
        selected = resumes[chosen]
        if job["id"] not in state["drafts"]:
            state["drafts"][job["id"]] = prepare_application(
                CATALOG, state["employer"], job, state["profile"], selected
            )
        else:
            state["drafts"][job["id"]]["resume"] = selected.copy()
        go("review")
    if secondary.button("Cancel and return to job"):
        go("browse")


def review():
    draft = state["drafts"][state["job"]["id"]]
    heading("Review your application", draft["job_title"])
    st.text(f"Résumé  {draft['resume']['label']} · {draft['resume']['name']}")
    if st.button("Edit profile and saved answers", type="tertiary"):
        state["profile_return"] = "review"
        go("profile")
    flagged = [answer for answer in draft["answers"] if answer.get("reason")]
    reused = [answer for answer in draft["answers"] if not answer.get("reason")]

    def render_answer(answer):
        key = f"review:{state.get('profile_revision', 0)}:{draft['job_id']}:{answer['id']}"
        confirm_key = f"{key}:confirm"
        if answer.get("reason"):
            st.caption(answer["reason"] + (" · Optional" if not answer.get("required", True) else ""))
        if answer["id"] == "email":
            st.text_input(answer["text"], value=draft["email"], disabled=True, key=key)
            return
        requires_confirmation = bool(answer.get("requires_confirmation"))

        def clear_confirmation():
            st.session_state[confirm_key] = False
            answer["confirmed"] = False

        value = question_input(
            answer, answer["value"], key, on_change=clear_confirmation if requires_confirmation else None
        ) or None
        if value != answer["value"]:
            answer["value"] = value
            answer["source"] = "student"
        if requires_confirmation:
            confirm_label = "I reviewed this answer"
            if not answer.get("required", True) and not value:
                confirm_label = "I reviewed this question and choose to leave it blank"
            answer["confirmed"] = st.checkbox(confirm_label, value=answer["confirmed"], key=confirm_key)

    if flagged:
        st.subheader("Needs your attention")
        for answer in flagged:
            with st.container(border=True):
                render_answer(answer)
    with st.expander(f"Filled from your profile · {len(reused)} fields"):
        st.caption("No review needed. You can still inspect or edit these answers.")
        for answer in reused:
            render_answer(answer)

    primary, secondary = st.columns(2)
    if primary.button("Preview application", type="primary"):
        pending = remaining_review(draft)
        if pending:
            st.error("Complete or confirm the following before continuing.")
            for question in pending:
                st.text(question)
        else:
            go("preview")
    if secondary.button("Back to résumé selection"):
        go("resume")


def show_snapshot(draft):
    st.text(f"Application email  {draft['email']}")
    st.text(f"Résumé  {draft['resume']['label']} · {draft['resume']['name']}")
    for answer in draft["answers"]:
        if answer["id"] == "email":
            continue
        with st.container(border=True):
            st.text(answer["text"])
            st.text(answer["value"] or "Left blank")


def preview():
    draft = state["drafts"][state["job"]["id"]]
    heading("Preview your application", f"{draft['job_title']} · {EMPLOYERS[draft['employer_id']]['name']}")
    st.info("This is a simulation. No real application will be sent.")
    show_snapshot(draft)
    primary, secondary = st.columns(2)
    if primary.button("Approve and simulate submission", type="primary"):
        if remaining_review(draft):
            st.error("Finish reviewing the required questions before approving.")
            return
        try:
            record, created = accounts.save_application(state["account"], draft, EMPLOYERS[draft["employer_id"]]["name"])
        except accounts.AccountError:
            st.error("Your application was not confirmed in My Applications. Try again. Your draft is still open.")
            return
        state["receipt"] = {"record": record, "snapshot": draft if created else None}
        state["completed"].add(draft["job_id"])
        state["drafts"].pop(draft["job_id"], None)
        go("receipt")
    if secondary.button("Back to edit answers"):
        go("review")


def receipt():
    saved = state["receipt"]
    record = saved["record"]
    heading("Application simulation complete", f"{record['job_title']} · {record['employer_name']}")
    st.html(
        f'<div class="receipt"><strong>Simulated confirmation</strong><br>Receipt {accounts.receipt_number(record)}'
        '<br>No real application was sent.</div>'
    )
    st.success("Saved to My Applications.")
    if saved["snapshot"]:
        with st.expander("View approved application"):
            show_snapshot(saved["snapshot"])
    else:
        st.info("This job already has a saved simulation in your account.")
    primary, secondary = st.columns(2)
    if primary.button("Next job", type="primary"):
        go("browse")
    if secondary.button("View My Applications"):
        go("history")


def history():
    account = state["account"]
    heading("My Applications", "Your saved simulations and any status updates you record yourself.")
    st.text(f"Signed in as {account['email']}")
    label = "Browse jobs" if state["profile"] else "Set up my profile"
    if st.button(label, type="primary"):
        go("directory" if state["profile"] else "profile")
    try:
        records = accounts.list_applications(account)
    except accounts.AccountError:
        st.error("BrightSwipe couldn’t load your history. Try again in a moment.")
        st.button("Reload applications")
        return
    state["completed"] = {record["job_id"] for record in records}
    if not records:
        st.info("Your saved applications will appear here after you approve a simulation.")
    for record in records:
        key = record["id"]
        saved_date = datetime.fromisoformat(record["created_at"]).astimezone(timezone.utc).strftime("%b %d, %Y")
        with st.container(border=True):
            st.subheader(record["job_title"])
            st.text(f"{record['employer_name']} · {saved_date} (UTC) · {accounts.receipt_number(record)}")
            st.caption("Simulated submission saved. No application was sent to the employer.")
            with st.form(f"tracking-status:{key}"):
                statuses = [None, *accounts.STATUSES]
                status = st.selectbox(
                    "Your tracking status", statuses, index=statuses.index(record["tracking_status"]),
                    format_func=lambda option: option or "Simulation saved",
                )
                if st.form_submit_button("Save status"):
                    try:
                        accounts.update_status(account, key, status)
                    except accounts.AccountError:
                        st.error("BrightSwipe couldn’t save this status. Try again.")
                    else:
                        st.rerun()


magic_link = st.components.v2.component(
    "brightswipe_magic_link",
    js=(ROOT / "magic_link.js").read_text(encoding="utf-8"),
)
magic_result = magic_link(key="magic-link", on_session_change=lambda: None)
if magic_result.get("session"):
    try:
        incoming = magic_result["session"]
        signed_in_account = accounts.verify_link(incoming.get("access_token"), incoming.get("refresh_token"))
    except accounts.AccountError:
        st.error("The sign-in link could not be verified. Please request another.")
    else:
        st.session_state.clear()
        st.session_state[STATE] = {**new_state("history"), "account": signed_in_account}
        st.rerun()

if state.get("account"):
    try:
        state["account"] = accounts.refresh_session(state["account"])
    except accounts.AccountError:
        st.session_state.clear()
        st.session_state[STATE] = new_state("sign-in")
        st.rerun()
elif state["page"] not in {"welcome", "sign-in"}:
    go("sign-in")

st.html(f"<style>{(ROOT / 'ui.css').read_text(encoding='utf-8')}</style>")
with st.container(key="topbar"):
    brand, history_nav, navigation, exit_nav = st.columns([2.5, 1.5, 1.65, 1.05], vertical_alignment="center")
    with brand:
        st.html(
            '<div class="brand"><span class="mark" aria-hidden="true">✦</span>'
            '<span>BrightSwipe</span><small>User test</small></div>'
        )
    if state.get("account"):
        with history_nav:
            if state["page"] != "history" and st.button("My Applications", type="tertiary"):
                go("history")
        with navigation:
            if state["page"] == "directory" and st.button("Edit profile", type="tertiary"):
                go("profile")
            if state["page"] in {"browse", "resume", "review", "preview", "receipt"} and st.button("Partner employers", type="tertiary"):
                go("directory")
        with exit_nav:
            if st.button("Sign out", type="tertiary"):
                try:
                    accounts.sign_out(state["account"])
                except accounts.AccountError:
                    pass
                st.session_state.clear()
                st.rerun()

PAGES = {
    "welcome": welcome, "sign-in": sign_in, "history": history, "profile": profile, "directory": directory,
    "browse": browse, "resume": select_resume, "review": review, "preview": preview, "receipt": receipt,
}
PAGES.get(state["page"], welcome)()
