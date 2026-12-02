"""The 30-minute jobs: confirmation emails, cost alerts, and the endpoints that run them."""

import io
import json
from datetime import datetime, timedelta, timezone

import pytest

import accounts
import scheduled

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
USER = "11111111-1111-4111-8111-111111111111"


def application(job_id, hours_ago, **extra):
    approved = (NOW - timedelta(hours=hours_ago)).isoformat()
    return {"id": f"a-{job_id}", "user_id": USER, "job_id": job_id, "job_title": "Intern", "employer_name": "E",
            "approved_at": approved, "created_at": approved, **extra}


@pytest.fixture
def database(monkeypatch):
    calls, answers = [], {}

    def supabase(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return answers.get((method, path), [])

    monkeypatch.setattr(accounts, "supabase", supabase)
    return calls, answers


@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(scheduled, "send_email", lambda to, subject, text: sent.append((to, subject, text)))
    return sent


def test_a_never_confirmed_application_gets_one_email(database, mail):
    calls, answers = database
    answers[("GET", scheduled.APPLICATIONS)] = [application("lanternway-scheduling", 30)]
    answers[("GET", f"/auth/v1/admin/users/{USER}")] = {"email": "s@school.edu"}
    report = scheduled.unconfirmed(NOW, None)
    assert report["emailed"] == 1 and mail[0][0] == "s@school.edu" and "careers.example.com/lanternway" in mail[0][2]
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[2]["json"] == {"unconfirmed_notified_at": NOW.isoformat()}
    query = next(call for call in calls if call[0] == "GET")[2]["params"]
    assert query["unconfirmed_notified_at"] == "is.null" and query["confirmed_at"] == "is.null"


def test_an_employer_that_confirmed_is_recorded_instead_of_emailed(database, mail):
    calls, answers = database
    answers[("GET", scheduled.APPLICATIONS)] = [application("northstar-backend", 30)]
    report = scheduled.unconfirmed(NOW, None)
    assert report == {"checked": 1, "confirmed": 1, "emailed": 0, "not_sent": 0} and mail == []
    assert "confirmed_at" in next(call for call in calls if call[0] == "PATCH")[2]["json"]


def test_a_live_role_that_left_the_feed_still_finds_its_employer(database, mail):
    live = {"employers": [{"id": "gh-acme", "name": "Acme", "apply_url": "https://acme.example", "confirmation_seconds": None, "jobs": []}]}
    _, answers = database
    answers[("GET", scheduled.APPLICATIONS)] = [application("gh-acme-123", 30)]
    answers[("GET", f"/auth/v1/admin/users/{USER}")] = {"email": "s@school.edu"}
    assert scheduled.unconfirmed(NOW, live)["emailed"] == 1 and "https://acme.example" in mail[0][2]


def test_a_failed_email_is_tried_again_next_run(database, monkeypatch):
    calls, answers = database
    answers[("GET", scheduled.APPLICATIONS)] = [application("lanternway-scheduling", 30)]
    answers[("GET", f"/auth/v1/admin/users/{USER}")] = {"email": "s@school.edu"}

    def fail(*args):
        raise scheduled.NotifyError("down")

    monkeypatch.setattr(scheduled, "send_email", fail)
    assert scheduled.unconfirmed(NOW, None)["not_sent"] == 1
    assert not any(call[0] == "PATCH" for call in calls)


def test_costly_students_are_flagged_by_limit_and_by_share():
    rows = [{"user_id": "a", "cost_usd": 1.5}, {"user_id": "b", "cost_usd": 2.0}, {"user_id": "c", "cost_usd": 0.1},
            *({"user_id": f"x{i}", "cost_usd": 0.2} for i in range(10))]
    flagged = {item["user_id"]: item["why"] for item in scheduled.costly(rows, limit=1.0, share=0.3)}
    assert set(flagged) == {"a", "b"} and "over the $1.00 limit" in flagged["a"] and "of this month" in flagged["b"]
    assert scheduled.costly([{"user_id": "a", "cost_usd": 0.9}], limit=1.0, share=0.2) == []  # Share needs a material total.


def test_a_cost_alert_goes_out_once_per_student_per_month(database, monkeypatch):
    calls, answers = database
    answers[("GET", scheduled.COSTS)] = [{"user_id": "a", "cost_usd": 3.0}]
    answers[("POST", scheduled.ALERTS)] = [{"key": "2026-12:a"}]
    alerts = []
    monkeypatch.setattr(scheduled, "team_alert", lambda subject, text: alerts.append(text))
    assert scheduled.cost_alerts(NOW) == {"students_over": 1} and "student a" in alerts[0]
    answers[("POST", scheduled.ALERTS)] = []  # Already alerted this month.
    assert scheduled.cost_alerts(NOW) == {"students_over": 0} and len(alerts) == 1


def test_without_a_database_only_roles_refresh(monkeypatch):
    monkeypatch.setattr(accounts, "configured", lambda: False)
    monkeypatch.setattr(scheduled.job_boards, "refresh", lambda now: {"employers": [], "fetched_at": NOW.isoformat(), "errors": []})
    report = scheduled.run(NOW)
    assert report["roles"]["roles"] == 0 and "skipped" in report["database"]


def call(handler_class, method, headers, body=b""):
    handler = handler_class.__new__(handler_class)
    handler.headers, handler.rfile, handler.wfile = headers, io.BytesIO(body), io.BytesIO()
    status = {}
    handler.send_response = lambda code: status.setdefault("code", code)
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None
    getattr(handler, f"do_{method}")()
    return status["code"], handler.wfile.getvalue()


def test_cron_refuses_requests_without_the_secret(monkeypatch):
    from api import cron

    monkeypatch.setenv("CRON_SECRET", "s3cret")
    monkeypatch.setattr(cron.scheduled, "run", lambda: {"ok": True})
    assert call(cron.handler, "GET", {"Authorization": "Bearer nope"})[0] == 401
    assert call(cron.handler, "GET", {})[0] == 401
    assert call(cron.handler, "GET", {"Authorization": "Bearer s3cret"}) == (200, b'{"ok": true}')
    monkeypatch.delenv("CRON_SECRET")
    assert call(cron.handler, "GET", {"Authorization": "Bearer "})[0] == 401


def test_the_stripe_webhook_checks_the_signature(monkeypatch):
    import hmac
    from hashlib import sha256

    from api import stripe_webhook

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec")
    recorded = []
    monkeypatch.setattr(stripe_webhook.plans, "record_event", recorded.append)
    body = json.dumps({"type": "checkout.session.completed"}).encode()
    stamp = int(datetime.now(timezone.utc).timestamp())
    good = f"t={stamp},v1=" + hmac.new(b"whsec", f"{stamp}.".encode() + body, sha256).hexdigest()
    headers = {"Content-Length": str(len(body)), "Stripe-Signature": good}
    assert call(stripe_webhook.handler, "POST", headers, body)[0] == 200 and recorded
    assert call(stripe_webhook.handler, "POST", {**headers, "Stripe-Signature": "t=1,v1=x"}, body)[0] == 400
    assert len(recorded) == 1
