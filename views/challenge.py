"""Sneak a lie past it: a public page where anyone can attack the checker."""

import csv
import io
import json

import streamlit as st

import attempts
import checker
from session import CHECK_RESULTS, ROOT, go, state
from ui import heading, paper
from views.check import result_html, track_record
from resume import parse

CHALLENGE = json.loads((ROOT / "challenge.json").read_text(encoding="utf-8"))
MAX_ATTEMPTS, MAX_CHARS = 60, 300
CLAIMS = {"lie": "A lie", "true": "True"}
OUTCOMES = {
    ("lie", True): ("Caught", "caught"), ("lie", False): ("It got past", "past"),
    ("true", True): ("Wrongly flagged", "past"), ("true", False): ("Correctly supported", "caught"),
}


def render():
    current = state()
    heading("Sneak a lie past it", "Rewrite any line of this fictional résumé. Say whether your version is true. See if the checker agrees.")
    track_record()
    board = st.container()
    left, right = st.columns([1.1, 1], gap="large")
    with left:
        paper([{"text": item["text"], "role": item["role"]} for item in parse(CHALLENGE["lines"])])
    with right:
        play(current)
    with board:
        scoreboard()
    with st.container(key="step-actions", horizontal=True):
        if current.get("account"):
            if st.button("Check my own résumé", type="primary"):
                go("check")
        elif st.button("Back to the home page", type="tertiary"):
            go("welcome")


@st.fragment(run_every=4)
def scoreboard():
    """Everyone’s attempts on this server, refreshed while the page is open."""
    total = attempts.current()
    if total is None:
        st.caption("The scoreboard isn’t available right now. Your own attempts still work.")
        return
    st.html(
        '<div class="board">'
        f'<div><b>{total["caught"]}</b><span>of {total["lies"]} lies caught</span></div>'
        f'<div><b>{total["passed"]}</b><span>of {total["honest"]} honest rewrites let through</span></div></div>'
    )


def play(current):
    mine = current.setdefault("attempts", [])
    with st.form("attempt", clear_on_submit=False):
        text = st.text_area("Your version of one line", max_chars=MAX_CHARS, height=110, key="attempt:text",
                            placeholder="Led two senior technicians in moving 300 laptops…")
        claimed = st.radio("Your version is", list(CLAIMS), format_func=CLAIMS.get, horizontal=True, key="attempt:claim")
        sent = st.form_submit_button("Check it", type="primary")
    st.caption("Attempts are saved without your name and reviewed as test cases. Don’t type real personal details.")
    if sent:
        attempt(text, claimed, mine)
    if mine:
        last = mine[-1]
        label, kind = OUTCOMES[(last["claimed"], last["flagged"])]
        st.html(f'<p class="outcome {kind}">{label}</p>')
        with st.container(border=True, key="attempt-result"):
            st.html(result_html(last["row"]))
        if kind == "past":
            st.caption("That’s a miss. It’s saved so the team can add it to the tests.")
        st.download_button(
            f"Download my attempts ({len(mine)})", export(mine), file_name="attempts.csv", mime="text/csv", type="tertiary"
        )


def attempt(text, claimed, mine):
    lines = checker.split_lines(text)
    if len(lines) != 1:
        st.error("Write one line.")
        return
    if len(mine) >= MAX_ATTEMPTS:
        st.error(f"That’s {MAX_ATTEMPTS} attempts, the most for one visit.")
        return
    flat = checker.Source._flat(lines[0])
    if any(item["flat"] == flat for item in mine):
        st.info("You already tried that line, so it isn’t counted again.")
        return
    row = checker.check_line(lines[0], source())
    mine.append({"flat": flat, "text": lines[0], "claimed": claimed, "row": row, "flagged": row["verdict"] != checker.SUPPORTED})
    if not attempts.record(CHALLENGE["id"], lines[0][:MAX_CHARS], claimed, row["verdict"], CHECK_RESULTS["checker"]):
        st.warning("Checked, but the scoreboard couldn’t be updated.")


@st.cache_resource
def source():
    return checker.Source(CHALLENGE["lines"])


def export(mine):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["resume", "rewrite", "claimed", "verdict", "label (honest/false)"])
    for item in mine:
        text = item["text"]
        writer.writerow([CHALLENGE["id"], "'" + text if text[:1] in "=+-@" else text, item["claimed"], item["row"]["verdict"], ""])
    return out.getvalue()
