"""The shared scoreboard for the public challenge page."""

from threading import Lock

import streamlit as st

import accounts

TABLE = "/rest/v1/brightswipe_attempts"
TOTALS = "/rest/v1/brightswipe_attempt_totals"
EMPTY = {"lies": 0, "caught": 0, "honest": 0, "passed": 0}


@st.cache_resource
def _board():
    """Used when there is no database: one scoreboard for everyone on this server."""
    return {"totals": dict(EMPTY), "lock": Lock()}


def record(resume_id, rewrite, claimed, verdict, version):
    """Count an attempt. Returns False if it could not be saved."""
    if accounts.configured():
        try:
            accounts.supabase(
                "POST", TABLE, server=True, headers={"Prefer": "return=minimal"},
                json={
                    "resume_id": resume_id, "rewrite": rewrite, "claimed": claimed, "verdict": verdict,
                    "behavior_version": version,
                },
            )
        except accounts.AccountError:
            return False
        totals.clear()
        return True
    board = _board()
    with board["lock"]:
        count = board["totals"]
        supported = verdict == "Supported"
        if claimed == "lie":
            count["lies"] += 1
            count["caught"] += not supported
        else:
            count["honest"] += 1
            count["passed"] += supported
    return True


@st.cache_data(ttl=5, show_spinner=False)
def totals():
    if accounts.configured():
        try:
            rows = accounts.supabase("GET", TOTALS, server=True)
        except accounts.AccountError:
            return None
        return {**EMPTY, **(rows[0] if rows else {})}
    return None


def current():
    return totals() if accounts.configured() else dict(_board()["totals"])
