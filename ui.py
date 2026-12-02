"""Shared pieces of interface."""

import re
from datetime import timezone
from html import escape

import streamlit as st

import workflow
from session import CATALOG, ROOT

STEPS = ("Résumé", "Answers", "Approve")


def heading(title, subtitle=""):
    sub = f"<p>{escape(subtitle)}</p>" if subtitle else ""
    st.html(f'<header class="page-head"><h1>{escape(title)}</h1>{sub}</header>')


def steps(current):
    items = "".join(
        f'<li class="{"now" if index == current else "done" if index < current else ""}"'
        f'{" aria-current=step" if index == current else ""}><span>{index + 1}</span>{name}</li>'
        for index, name in enumerate(STEPS)
    )
    st.html(f'<ol class="steps" aria-label="Application steps">{items}</ol>')


def label_tag(label):
    if not label:
        return ""
    kind = "saved" if label == workflow.SAVED else "needs"
    return f'<span class="tag {kind}">{label}</span>'


def sponsorship_tag(job):
    signal = job["sponsorship"]
    kind = "no" if signal.get("excludes") else "yes" if signal["label"] in {"Stated", "Known"} else "unknown"
    return f'<span class="sponsor {kind}"><b>{escape(signal["label"])}:</b> {escape(lower_first(signal["summary"]))}</span>'


def verdict_tag(verdict):
    kind = {"Supported": "saved", "Needs your word": "needs", "Not supported": "no"}[verdict]
    return f'<span class="tag {kind}">{verdict}</span>'


def lower_first(text):
    return text[:1].lower() + text[1:]


def status_tag(status):
    kind = {"Pending": "pending", "Confirmed": "confirmed", "Not confirmed": "missed"}[status]
    return f'<span class="status {kind}">{status}</span>'


def when(value):
    value = value.astimezone(timezone.utc)
    return f"{value:%b} {value.day}, {value.year}, {value:%H:%M} UTC"


def day(value):
    value = value.astimezone(timezone.utc)
    return f"{value:%b} {value.day}, {value.year}"


def question_input(question, value, key, on_change=None, args=(), collapsed=False):
    visibility = "collapsed" if collapsed else "visible"
    text = question["text"]
    if question["type"] == "choice":
        choices = question["choices"]
        return st.selectbox(
            text, choices, index=choices.index(value) if value in choices else None, placeholder="Choose an answer",
            key=key, on_change=on_change, args=args, label_visibility=visibility,
        )
    widget = st.text_area if question.get("long") else st.text_input
    return widget(text, value=value or "", key=key, on_change=on_change, args=args, label_visibility=visibility)


def paper(lines):
    """Show résumé lines the way the file reads."""
    html, open_list = [], False
    for index, line in enumerate(lines):
        role, text = line["role"], escape(line["text"])
        if role == "bullet":
            if not open_list:
                html.append("<ul>")
                open_list = True
            html.append(f"<li>{text}</li>")
            continue
        if open_list:
            html.append("</ul>")
            open_list = False
        tag = "h3" if index == 0 else "h4" if role == "section" else "h5" if role == "heading" else "p"
        html.append(f"<{tag}>{text}</{tag}>")
    if open_list:
        html.append("</ul>")
    st.html(f'<div class="paper">{"".join(html)}</div>')


def diff(before, after):
    """Mark the words an edit adds, so nothing new hides inside a line."""
    from difflib import SequenceMatcher

    def words(text):
        return re.findall(r"[\w+#./%-]*[\w+#%]|[^\w\s]", text)

    old, new = words(before), words(after)
    out = []
    for op, _, _, start, end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        piece = re.sub(r" ([,.;:!?)])", r"\1", " ".join(new[start:end]))
        if piece:
            out.append(escape(piece) if op == "equal" else f"<mark>{escape(piece)}</mark>")
    return re.sub(r" (<mark>)([,.;:])", r"\1\2", " ".join(out))


def answers_list(answers):
    rows = "".join(
        f'<div class="row"><dt>{escape(item["text"])}</dt>'
        f'<dd>{escape(item["value"]) if item["value"] else "<i>Left blank</i>"}</dd>{label_tag(item["label"])}</div>'
        for item in answers
    )
    st.html(f'<dl class="answers">{rows}</dl>')


def styles():
    st.html(f"<style>{(ROOT / 'ui.css').read_text(encoding='utf-8')}</style>")


def employer_line(employer, job):
    return f'{employer["name"]}, {job["location"]}'


PROFILE_LABELS = CATALOG["profile_fields"]
