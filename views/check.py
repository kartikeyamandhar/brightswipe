"""Check my AI: compare what an AI wrote with the student's résumé and saved answers."""

import re
from html import escape

import streamlit as st

import checker
from resume import BULLET, build_docx, parse
from session import CHECK_RESULTS, QUESTIONS, go, now, profile, state
from ui import heading, verdict_tag

MODES = {"Résumé lines": "resume", "A form answer": "answer"}
EXAMPLE = """Skills
Python, SQL, REST APIs, Docker, Git, Java, Kubernetes
Experience
Software Developer, Campus IT, June 2025 to present
• Developed Python scripts that sync 12,000 student records into PostgreSQL nightly
• Added unit tests to a ticket routing service, improving reliability by 40%
Projects
Campus Inventory API
• Designed SQL tables, reducing report time from 40 seconds to 6
• Led development of REST APIs that track lab equipment for 4 departments
Course Planner
• Shared it with 60 classmates and resolved the issues they reported"""


def render():
    current = state()
    if not profile():
        go("profile")
    heading("Check my AI", "Use any AI to write. BrightSwipe compares every line with your résumé and shows what doesn’t hold up.")
    track_record()
    mode = MODES[st.segmented_control(
        "What are you checking?", list(MODES), default="Résumé lines", key="check:mode", required=True,
        label_visibility="collapsed",
    )]
    if mode == "resume":
        resume_lines()
    else:
        form_answer()
    with st.container(key="step-actions", horizontal=True):
        if st.button("Try to sneak a lie past it", type="tertiary"):
            go("challenge")


def track_record():
    """Publish the last blind result, whatever it was."""
    last = CHECK_RESULTS["blind"][-1]
    st.caption(
        f"Preview, not released. In the last blind test it caught {last['caught']} of {last['false']} false rewrites and flagged "
        f"{last['flagged']} of {last['honest']} honest ones, so it isn’t ready to rely on."
    )


def pick_resume():
    resumes = profile()["resumes"]
    labels = {item["id"]: item["label"] for item in resumes}
    if len(resumes) == 1:
        return resumes[0]
    chosen = st.radio("Compare with", list(labels), format_func=labels.get, horizontal=True, key="check:resume")
    return next(item for item in resumes if item["id"] == chosen)


def use_example():
    st.session_state["check:text"] = EXAMPLE


def resume_lines():
    resume = pick_resume()
    text = st.text_area(
        "Paste what the AI wrote", key="check:text", height=220, max_chars=checker.MAX_TEXT,
        placeholder="One line or the whole résumé. Keep each bullet on its own line.",
    )
    with st.container(horizontal=True):
        pressed = st.button("Check it", type="primary", key="check:go")
        if state()["account"].get("demo"):
            st.button("Use an example", on_click=use_example, type="tertiary")
    if pressed:
        lines = checker.split_lines(text)
        if not lines:
            st.error("Paste at least one line to check.")
            return
        state()["check"] = {
            "resume": resume["id"], "text": text, "raw": lines, "choices": {}, "round": state().get("check", {}).get("round", 0) + 1,
            "rows": checker.check_text(text, resume["lines"], profile()),
        }
    done = state().get("check")
    if not done:
        return
    if done["resume"] != resume["id"] or done["text"] != text:
        st.info("The text or résumé changed. Check it again to update the results.")
        return
    tally(done["rows"])
    for index, row in enumerate(done["rows"]):
        if row["verdict"] is None:
            st.html(f'<p class="check-section">{escape(row["text"])}</p>')
        else:
            result(row, index, done)
    finished(done, resume)


def tally(rows):
    counts = {name: sum(row["verdict"] == name for row in rows) for name in (checker.SUPPORTED, checker.ASK, checker.REJECT)}
    st.html('<p class="tally">' + " ".join(f"{verdict_tag(name)} <b>{count}</b>" for name, count in counts.items()) + "</p>")


def marked(text, words):
    """Highlight the words a reason points at."""
    spans = sorted({word for word in words if word}, key=len, reverse=True)
    if not spans:
        return escape(text)
    pattern = re.compile("|".join(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])" for word in spans), re.I)
    out, last = [], 0
    for match in pattern.finditer(text):
        out += [escape(text[last:match.start()]), f"<mark>{escape(match.group())}</mark>"]
        last = match.end()
    return "".join(out) + escape(text[last:])


def result_html(row):
    reasons = list(dict.fromkeys(reason["why"] for reason in row["reasons"]))
    words = [word for reason in row["reasons"] for word in reason["words"]]
    why = "".join(f"<li>{escape(text)}</li>" for text in reasons)
    sources = "".join(f"<p>{escape(item['text'])}</p>" for item in row["sources"])
    note = "Same as your résumé." if row["same"] else "Every part matches your résumé." if row["verdict"] == checker.SUPPORTED else ""
    return (
        f'<div class="checked"><div class="line">{verdict_tag(row["verdict"])}<p>{marked(row["text"], words)}</p></div>'
        + (f'<ul class="why">{why}</ul>' if why else f'<p class="quiet">{note}</p>')
        + (f'<div class="from"><b>From your résumé</b>{sources}</div>' if sources and not row["same"] else "")
        + "</div>"
    )


def options(row):
    choices = []
    if row["verdict"] == checker.ASK:
        choices.append("true")
    if row["sources"]:
        choices.append("mine")
    return [*choices, "remove"]


LABELS = {"true": "It’s true, keep it", "mine": "Use my line", "remove": "Leave it out"}


def result(row, index, done):
    with st.container(border=True, key=f"checked:{index}"):
        st.html(result_html(row))
        if row["verdict"] == checker.SUPPORTED:
            return
        choice = st.segmented_control(
            f"What to do with line {index + 1}", options(row), format_func=LABELS.get, key=f"check:choice:{done['round']}:{index}",
            default=done["choices"].get(index), label_visibility="collapsed",
        )
        if choice:
            done["choices"][index] = choice
        else:
            done["choices"].pop(index, None)
        if row["verdict"] == checker.REJECT:
            st.caption("If this is true, add it to your résumé first. Then it will check out.")


def final_lines(done):
    """Supported lines plus the student's decisions. Undecided lines are left out."""
    lines = []
    for index, (row, raw) in enumerate(zip(done["rows"], done["raw"])):
        bullet = "• " if BULLET.match(raw) else ""
        choice = done["choices"].get(index)
        if row["verdict"] is None or row["verdict"] == checker.SUPPORTED or choice == "true" and row["verdict"] == checker.ASK:
            lines.append(bullet + row["text"])
        elif choice == "mine":
            lines.extend(bullet + source["text"] for source in row["sources"] if bullet + source["text"] not in lines)
    return lines


def finished(done, resume):
    undecided = [
        index for index, row in enumerate(done["rows"])
        if row["verdict"] in {checker.ASK, checker.REJECT} and index not in done["choices"]
    ]
    lines = final_lines(done)
    if undecided:
        st.caption(
            f"{len(undecided)} {'line is' if len(undecided) == 1 else 'lines are'} undecided and will be left out."
        )
    if not lines:
        return
    with st.container(horizontal=True):
        st.download_button("Download the checked version", build_docx(parse(lines)), file_name=f"{resume['label']}-checked.docx", key="check:docx")
        st.download_button("Download as text", "\n".join(lines), file_name=f"{resume['label']}-checked.txt", type="tertiary", key="check:txt")


def form_answer():
    resume = pick_resume()
    choices = [*QUESTIONS, "other"]
    key = st.selectbox(
        "Which question is it for?", choices, key="check:question",
        format_func=lambda item: "Another question" if item == "other" else QUESTIONS[item]["text"],
    )
    question = QUESTIONS.get(key) or {
        "text": st.text_input("Copy the question exactly", key="check:other", max_chars=500), "type": "text",
    }
    answer = st.text_area("Paste the answer the AI gave", key="check:answer", max_chars=4000, height=120)
    if not st.button("Check it", type="primary", key="check:answer-go"):
        return
    if not answer.strip() or not question["text"].strip():
        st.error("Add both the question and the answer.")
        return
    rows = checker.check_answer(question, answer, profile(), resume["lines"], now())
    for row in rows if isinstance(rows, list) else [rows]:
        if row["verdict"]:
            with st.container(border=True):
                st.html(result_html(row))
