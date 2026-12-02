"""Ranked roles. Phones get a swipe deck; laptops get a list with Apply Now."""

from html import escape

import streamlit as st

import matching
import workflow
from session import ROOT, catalog, completed_jobs, drafts, go, now, persist, profile, state, workspace
from ui import employer_line, heading, lower_first, sponsorship_tag

KINDS = {"All": None, "Internships": "Internship", "Entry level": "Entry level"}


def render():
    current = state()
    if not profile():
        go("profile")
    heading("Roles for you", "Best match first. Roles that won’t sponsor rank last.")
    source = catalog()
    if source.get("fetched_at"):
        fetched = workflow.parse_time(source["fetched_at"])
        minutes = max(0, int((now() - fetched).total_seconds() // 60))
        st.caption(
            f"Live roles from employers’ Greenhouse and Ashby job boards, updated "
            f"{'just now' if minutes < 1 else f'{minutes} min ago'}. They refresh every 30 minutes."
            + (f" Couldn’t reach: {', '.join(source['errors'])}." if source.get("errors") else "")
        )
    with st.container(key="filters", horizontal=True, vertical_alignment="center"):
        kind = st.segmented_control(
            "Show", list(KINDS), default="All", key="feed:kind", label_visibility="collapsed", required=True
        )
        hide = st.toggle("Hide roles that won’t sponsor", key="feed:hide")

    hidden = completed_jobs()
    ranked = matching.rank_feed(source, profile(), now().date(), hidden)
    skipped = [role for role in ranked if role["job"]["id"] in workspace()["skipped"]]
    roles = [
        role for role in ranked
        if role["job"]["id"] not in workspace()["skipped"] and role["job"]["id"] not in drafts()
        and (not KINDS[kind] or role["job"]["kind"] == KINDS[kind])
        and not (hide and role["job"]["sponsorship"].get("excludes"))
    ]
    resume_drafts([role for role in ranked if role["job"]["id"] in drafts()])
    if not roles and not (drafts() and kind == "All" and not hide):
        st.info(
            "No roles match these filters. Change the filters to see more." if kind != "All" or hide
            else "You’ve been through every open role. Bring back a skipped role below, or check your applications."
        )
    elif roles:
        with st.container(key="deck"):
            deck(roles)
        with st.container(key="list"):
            for role in roles:
                listing(role)
    if skipped:
        with st.expander(f"Skipped roles ({len(skipped)})"):
            for role in skipped:
                with st.container(horizontal=True, vertical_alignment="center", key=f"skipped:{role['job']['id']}"):
                    st.markdown(f"{role['job']['title']}, {role['employer']['name']}")
                    if st.button("Bring back", key=f"restore:{role['job']['id']}"):
                        workspace()["skipped"].remove(role["job"]["id"])
                        persist()
                        st.rerun()


def resume_drafts(open_drafts):
    for role in open_drafts:
        job = role["job"]
        with st.container(key=f"draft:{job['id']}", horizontal=True, vertical_alignment="center"):
            st.html(f'<p class="draft-note"><b>{escape(job["title"])}</b> is prepared and waiting for you.</p>', width="stretch")
            if st.button("Continue", key=f"continue:{job['id']}", type="primary"):
                open_job(job["id"])


def open_job(job_id):
    current = state()
    current["job"] = job_id
    current["deck_round"] = current.get("deck_round", 0) + 1
    draft = drafts().get(job_id)
    go(draft["step"] if draft else "tailor")


def skip(job_id):
    state()["deck_round"] = state().get("deck_round", 0) + 1
    if job_id not in workspace()["skipped"]:
        workspace()["skipped"].append(job_id)
    drafts().pop(job_id, None)
    persist()
    st.rerun()


def listing(role):
    job, employer = role["job"], role["employer"]
    with st.container(key=f"role:{job['id']}"):
        score, body, actions = st.columns([1.35, 4.6, 1.25], vertical_alignment="top")
        score.html(
            f'<div class="score"><b>{role["result"]["score"]}</b><span>% match</span></div>{sponsorship_tag(job)}'
        )
        body.html(
            f'<div class="role"><h2>{escape(job["title"])}</h2>'
            f'<p class="where">{escape(employer_line(employer, job))}</p>'
            f'<p>{escape(role["reason"])}</p></div>'
        )
        with body.expander("Read the job description"):
            description(role)
        if actions.button("Apply now", key=f"apply:{job['id']}", type="primary", width="stretch"):
            open_job(job["id"])
        if actions.button("Skip", key=f"skip:{job['id']}", type="tertiary", width="stretch"):
            skip(job["id"])


def description(role):
    job, result = role["job"], role["result"]
    st.markdown(job["description"])
    st.markdown("**You’ll**\n\n" + "\n".join(f"- {item}" for item in job["work"]))
    st.markdown(f"**Required:** {', '.join(job['required'])}  \n**Helpful:** {', '.join(job['preferred'])}")
    st.markdown(f"**Sponsorship:** {job['sponsorship']['detail']}")
    if job.get("closes"):
        st.markdown(f"**Closes:** {job['closes']}")
    if job.get("url"):
        st.markdown(f"[Read the full posting on {role['employer']['name']}’s job board]({job['url']})")
    parts, most = result["parts"], matching.WEIGHTS
    st.caption(
        f"How the {result['score']}% adds up: required skills {parts['required']} of {most['required']}, "
        f"helpful skills {parts['preferred']} of {most['preferred']}, graduation date {parts['level']} of {most['level']}, "
        f"skills shown in your work {parts['evidence']} of {most['evidence']}. Sponsorship isn’t part of the score. "
        f"Scored with your {profile()['resumes'][role['resume']]['label']} résumé."
    )


def deck(roles):
    role = roles[0]
    job, employer = role["job"], role["employer"]
    card = st.components.v2.component(
        "brightswipe_deck",
        html=(ROOT / "deck.html").read_text(encoding="utf-8"),
        css=(ROOT / "deck.css").read_text(encoding="utf-8"),
        js=(ROOT / "swipe.js").read_text(encoding="utf-8"),
    )
    result = card(
        key=f"deck:{job['id']}:{state().get('deck_round', 0)}",
        data={
            "score": role["result"]["score"], "title": job["title"], "where": employer_line(employer, job),
            "kind": job["kind"], "reason": role["reason"], "description": job["description"], "work": job["work"],
            "required": ", ".join(job["required"]), "preferred": ", ".join(job["preferred"]),
            "signal": f"{job['sponsorship']['label']}:", "summary": lower_first(job["sponsorship"]["summary"]),
            "detail": job["sponsorship"]["detail"],
            "tone": "no" if job["sponsorship"].get("excludes") else "yes" if job["sponsorship"]["label"] != "Unknown" else "unknown",
            "left": len(roles),
        },
        on_action_change=lambda: None,
    )
    action = result.get("action")
    if action == "skip":
        skip(job["id"])
    if action == "prepare":
        open_job(job["id"])
