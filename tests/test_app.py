"""Screens, run headlessly with the sample account and with a failing account service."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import accounts

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def button(app, label):
    return next(item for item in app.button if item.label == label)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(accounts, "configured", lambda: False)
    app = AppTest.from_file(APP, default_timeout=20).run()
    button(app, "Try the sample account").click().run()
    assert not app.exception
    return app


def open_first_role(app):
    next(item for item in app.button if item.label == "Apply now").click().run()
    assert not app.exception


def test_every_screen_renders(app):
    for key in ("nav:feed", "nav:applications", "nav:profile", "nav:account"):
        app.button(key=key).click().run()
        assert not app.exception, key


def test_preparing_sends_nothing(app):
    open_first_role(app)
    state = app.session_state["brightswipe"]
    assert state["page"] == "tailor" and state["applications"] == [] and list(state["workspace"]["drafts"]) == ["northstar-backend"]


def test_approval_is_refused_until_everything_required_is_answered(app):
    open_first_role(app)
    # AppTest keeps widgets from the previous screen after a rerun, so open this one fresh.
    state = {**app.session_state["brightswipe"], "page": "answers"}
    app = AppTest.from_file(APP, default_timeout=20)
    app.session_state["brightswipe"] = state
    app.run()
    button(app, "See the full application").click().run()
    assert app.session_state["brightswipe"]["page"] == "answers"
    message = app.error[0].value
    assert "available to start" in message and "Candidate account" in message and "graduation" in message


def test_a_draft_from_other_behavior_goes_back_to_review_instead_of_failing(app):
    open_first_role(app)
    state = app.session_state["brightswipe"]
    draft = state["workspace"]["drafts"]["northstar-backend"]
    for answer in draft["answers"]:
        if answer["value"] is None:
            answer["value"] = answer["choices"][0] if answer["type"] == "choice" else "x"
    draft["resume"].update(job_id="northstar-backend", sha256="stale")
    state["workspace"]["employer_accounts"]["northstar"] = {"status": "active", "email": "x", "consented_at": "2026-11-30T00:00:00+00:00"}
    state["page"] = "approve"
    app.session_state["brightswipe"] = state
    app.run()
    assert not app.exception and app.session_state["brightswipe"]["page"] == "tailor"
    assert "changed since you reviewed" in app.warning[0].value


def test_the_tailoring_cap_turns_suggestions_off(app, monkeypatch):
    import plans

    monkeypatch.setitem(plans.PLANS["pilot"], "tailoring", 0)
    open_first_role(app)
    assert any("Résumé tailoring" in item.value for item in app.info)
    assert not any("Suggested edits" in item.value for item in app.subheader)


def test_the_free_plan_stops_new_applications_at_its_cap(app, monkeypatch):
    import plans

    monkeypatch.setenv("BRIGHTSWIPE_BILLING", "on")
    monkeypatch.setitem(plans.PLANS["free"], "applications", 0)
    app.session_state["brightswipe"].pop("allowance", None)
    open_first_role(app)
    assert any("all 0 applications" in item.value for item in app.warning)
    assert app.session_state["brightswipe"]["workspace"]["drafts"] == {}


def test_account_shows_the_pilot_plan_and_an_invite_link(app):
    app.button(key="nav:account").click().run()
    assert not app.exception
    assert any("free during the pilot" in item.value for item in app.caption)
    assert any("/?ref=" in item.value for item in app.code)


def test_a_failed_load_never_leaves_an_empty_profile_to_save(monkeypatch):
    """Regression: saving after a half-finished sign-in would have replaced the student's profile."""
    import store

    def down(self):
        raise accounts.AccountError(503)

    monkeypatch.setattr(accounts, "configured", lambda: True)
    monkeypatch.setattr(accounts, "send_link", lambda email: None)
    monkeypatch.setattr(accounts, "verify_code", lambda email, code: {
        "id": "1", "email": email, "access_token": "a", "refresh_token": "r", "expires_at": 9e12,
    })
    monkeypatch.setattr(store.SupabaseStore, "load_workspace", down)
    from session import new_state

    app = AppTest.from_file(APP, default_timeout=20)
    app.session_state["brightswipe"] = {**new_state("sign-in"), "restore_tried": True}
    app.run()
    app.text_input[0].input("a@b.edu").run()
    button(app, "Email me a sign-in link").click().run()
    next(item for item in app.text_input if "six-digit" in item.label).input("123456").run()
    button(app, "Sign in with code").click().run()
    state = app.session_state["brightswipe"]
    assert not app.exception and state["page"] == "sign-in" and "account" not in state


def test_checking_is_hidden_until_it_passes(app, monkeypatch):
    monkeypatch.delenv("BRIGHTSWIPE_PREVIEW", raising=False)
    assert "Check" not in [item.label for item in app.button]
    state = {**app.session_state["brightswipe"], "page": "check"}
    fresh = AppTest.from_file(APP, default_timeout=20)
    fresh.session_state["brightswipe"] = state
    fresh.run()
    assert not fresh.exception and fresh.session_state["brightswipe"]["page"] == "feed"


def test_preview_shows_the_check_and_challenge_screens(app, monkeypatch):
    monkeypatch.setenv("BRIGHTSWIPE_PREVIEW", "1")
    for page in ("check", "challenge"):
        fresh = AppTest.from_file(APP, default_timeout=20)
        fresh.session_state["brightswipe"] = {**app.session_state["brightswipe"], "page": page}
        fresh.run()
        assert not fresh.exception and fresh.session_state["brightswipe"]["page"] == page
        assert any("flagged 44 of 50 honest" in item.value for item in fresh.caption)
