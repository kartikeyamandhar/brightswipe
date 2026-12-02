"""Step 1: the résumé. BrightSwipe picks the best fit and suggests traceable edits."""

from datetime import timedelta
from html import escape

import streamlit as st

import accounts
import matching
import tailoring
import workflow
from session import (
    allowance, applications_left,
    accepted_edits, catalog, open_job, base_resume, check_enabled, drafts, go, now, persist, profile, resume_bytes,
    resume_reference, state, store, suggestions,
)
from ui import diff, employer_line, heading, paper, steps



def start_draft(job_id):
    """Prepare the application with the best-fitting résumé. Nothing is sent."""
    employer, job = open_job(job_id)
    index, result = matching.best_resume(profile()["resumes"], profile()["fields"].get("graduation", ""), job)
    resume = profile()["resumes"][index]
    draft = workflow.prepare_application(catalog(), employer["id"], job, profile(), resume_reference(resume), now())
    draft.update(
        base_resume=resume["id"], recommended=resume["id"], match_score=result["score"], confirmations={},
        decisions={}, step="tailor", account=None,
    )
    drafts()[job_id] = draft
    persist()
    return draft


def tailoring_allowed(job_id):
    """Count one tailoring request per role, up to the monthly cap."""
    current = state()
    if job_id in current.setdefault("tailored_jobs", set()):
        return True
    limit = allowance()["tailoring"]
    try:
        used = store().usage_since("resume_tailoring", now() - timedelta(days=30))
        if job_id not in used:
            if len(used) >= limit:
                return False
            store().record_usage("resume_tailoring", workflow.VERSION, job_id)
    except accounts.AccountError:
        st.warning("BrightSwipe couldn’t check your tailoring limit, so suggestions are off for now. Your original résumé still works.")
        return False
    current["tailored_jobs"].add(job_id)
    return True


def build_resume(draft):
    """Attach the original, or the tailored version made from accepted edits."""
    employer, job = open_job(draft["job_id"])
    base, accepted = base_resume(draft), accepted_edits(draft)
    if accepted:
        draft["resume"] = resume_reference(
            tailoring.tailored_file(base, accepted, draft["confirmations"], employer["name"], job)
        )
    else:
        draft["resume"] = resume_reference(base)


def render():
    job_id = state()["job"]
    employer, job = open_job(job_id)
    if job_id not in drafts() and applications_left() == 0:
        at_cap(employer, job)
        return
    draft = drafts().get(job_id) or start_draft(job_id)
    heading(job["title"], employer_line(employer, job))
    steps(0)

    st.subheader("Your résumé for this role")
    resumes = profile()["resumes"]
    graduation = profile()["fields"].get("graduation", "")
    scores = {
        item["id"]: matching.score_resume(matching.resume_facts(item["lines"]), graduation, job)["score"]
        for item in resumes
    }
    ids = [item["id"] for item in resumes]
    labels = {item["id"]: item["label"] for item in resumes}
    if len(resumes) > 1:
        chosen = st.radio(
            "Résumé to start from", ids, index=ids.index(draft["base_resume"]), key=f"base:{job_id}",
            format_func=lambda key: f"{labels[key]}, {scores[key]}% match"
            + (" (best fit)" if key == draft["recommended"] else ""),
        )
    else:
        chosen = ids[0]
        st.markdown(f"{labels[chosen]}, {scores[chosen]}% match")
    if chosen != draft["base_resume"]:
        draft.update(base_resume=chosen, match_score=scores[chosen], confirmations={}, decisions={})
        persist()
    allowed = tailoring_allowed(job_id)
    if allowed:
        reword(draft, job)
        edits(draft, job)
    else:
        draft["decisions"] = {}
        limit = allowance()["tailoring"]
        st.info(
            f"Résumé tailoring is limited to {limit} roles every 30 days. Your original résumé will be used for this one."
            if limit else "Résumé tailoring is part of Pro, or comes with inviting a classmate (see Account). "
            "Your original résumé will be used for this one."
        )

    build_resume(draft)
    tailored = bool(draft["resume"].get("job_id"))
    with st.expander("See the tailored résumé" if tailored else "See the résumé that will be used"):
        paper(draft["resume"]["lines"])
        if tailored:
            st.caption(
                ("This is your own document with the accepted edits, so its layout is kept. " if draft["resume"].get("kept_layout")
                 else "This version is a plain, single-column document; upload your résumé as a DOCX to keep its layout. ")
                + "Your original file doesn’t change, and this version is only for this role."
            )
        st.download_button(
            f"Download {draft['resume']['name']}", resume_bytes(draft), file_name=draft["resume"]["name"],
            key=f"download:{job_id}:{draft['resume']['sha256'][:8]}",
        )

    pending = [item for item in suggestions(draft) if item["id"] not in draft["decisions"]] if allowed else []
    with st.container(key="step-actions", horizontal=True):
        if st.button("Continue to answers", type="primary"):
            draft["step"] = "answers"
            persist()
            go("answers")
        if st.button("Back to roles", type="tertiary"):
            go("feed")
    if pending:
        st.caption(
            f"{len(pending)} {'suggestion hasn’t' if len(pending) == 1 else 'suggestions haven’t'} been decided. "
            "Undecided suggestions aren’t used."
        )


def reword(draft, job):
    """Ask Claude once per draft and résumé for bullet rewrites. Failures fall back to rules-only edits."""
    import rewording

    known = draft.get("rewrites") or {}
    if not rewording.enabled() or known.get("resume") == draft["base_resume"]:
        return
    with st.spinner("Looking for bullets to reword for this role…"):
        try:
            items, spent = rewording.propose(base_resume(draft)["lines"], job)
        except rewording.RewordError:
            items, spent = [], 0.0
            st.caption("AI rewording isn’t available right now, so only BrightSwipe’s own edits are shown.")
    draft["rewrites"] = {"resume": draft["base_resume"], "items": items}
    try:
        store().record_usage("resume_rewording", workflow.VERSION, job["id"], cost_usd=spent)
    except accounts.AccountError:
        pass  # The cost view misses this one call; the edits still work.
    persist()


def at_cap(employer, job):
    plan = allowance()
    heading(job["title"], employer_line(employer, job))
    st.warning(
        f"You’ve used all {plan['applications']} applications in your {plan['name']} plan for the last 30 days, "
        "so BrightSwipe can’t prepare a new one yet. Drafts you’ve already started still work."
    )
    with st.container(key="step-actions", horizontal=True):
        if plan["plan"] == "free" and st.button("See Pro", type="primary"):
            go("account")
        if st.button("Back to roles", type="tertiary"):
            go("feed")


def edits(draft, job):
    items = tailoring.parse(base_resume(draft)["lines"])
    questions = tailoring.confirmation_questions(items, [*job["required"], *job["preferred"]])
    found = suggestions(draft)
    if not found and not questions:
        st.caption("BrightSwipe found no edits it could trace to your résumé, so your original is ready to go.")
        return
    heading_row = st.container(key="edits-head", horizontal=True, vertical_alignment="center")
    heading_row.subheader("Suggested edits")
    if check_enabled() and heading_row.button("Check an AI’s version instead", type="tertiary"):
        go("check")
    st.caption("Each edit uses only what’s already on your résumé, shown beside the line it came from. Nothing changes until you accept it.")
    for item in found:
        suggestion(draft, item)
    for question in questions:
        confirm(draft, question)


def suggestion(draft, item):
    decision = draft["decisions"].get(item["id"])
    with st.container(border=True, key=f"edit:{draft['job_id']}:{item['id']}"):
        st.html(f'<div class="edit"><h3>{escape(item["title"])}</h3><p>{escape(item["why"])}</p></div>')
        before, after = st.columns(2)
        if item["kind"] == "move":
            rows = lambda titles: "".join(f"<li>{escape(title)}</li>" for title in titles)
            before.html(f'<div class="side"><b>On your résumé</b><ol>{rows(item["before"])}</ol></div>')
            after.html(f'<div class="side new"><b>Suggested order</b><ol>{rows(item["after"])}</ol></div>')
        else:
            before.html(f'<div class="side"><b>On your résumé</b><p>{escape(item["before"])}</p></div>')
            marked = escape(item["after"]) if item["kind"] == "skills" else diff(item["before"], item["after"])
            after.html(f'<div class="side new"><b>Suggested</b><p>{marked}</p></div>')
        if item["kind"] == "confirm":
            st.caption(f"Also from your résumé: “{item['sources'][1]['text']}”")
        choice = st.segmented_control(
            f"Decision for {item['title']}", ["accept", "reject"], selection_mode="single", default=decision,
            format_func={"accept": "Accept", "reject": "Reject"}.get, key=f"decide:{draft['job_id']}:{item['id']}",
            label_visibility="collapsed",
        )
    if choice != decision:
        if choice:
            draft["decisions"][item["id"]] = choice
        else:
            draft["decisions"].pop(item["id"], None)
        persist()


def confirm(draft, question):
    skill = question["skill"]
    with st.container(border=True, key=f"confirm:{draft['job_id']}:{skill}"):
        st.html(
            f'<div class="edit"><h3>Where did you use {escape(skill)}?</h3><p>The posting asks for it and your résumé lists it, '
            'but no line shows it. BrightSwipe won’t guess. Choose a line only if it’s true.</p></div>'
        )
        choices = {item["line"]: f"{item['title']}: {item['text']}" for item in question["choices"]}
        options = [None, *choices]
        before = draft["confirmations"].get(skill)
        chosen = st.selectbox(
            f"Line where you used {skill}", options, index=options.index(before) if before in options else 0,
            format_func=lambda key: choices.get(key, "Don’t add it"), key=f"where:{draft['job_id']}:{draft['base_resume']}:{skill}",
            label_visibility="collapsed",
        )
    if chosen != before:
        for key in [key for key in draft["decisions"] if key.startswith(f"confirm:{skill}:")]:
            draft["decisions"].pop(key)
        if chosen is None:
            draft["confirmations"].pop(skill, None)
        else:
            draft["confirmations"][skill] = chosen
        persist()
        st.rerun()
