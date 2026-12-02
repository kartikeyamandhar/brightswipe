"""Work that runs on a schedule, every 30 minutes, from api/cron.py.

1. Refresh live roles, so the first student after a quiet spell doesn't wait for the job boards.
2. Email a student when an employer hasn't confirmed an application within 24 hours, once per application.
3. Alert the team when one student's AI cost this month passes the limit, or one student drives an
   outsized share of the month's spend, once per student per month.

Emails go through Resend (RESEND_API_KEY, BRIGHTSWIPE_EMAIL_FROM). Team alerts go to
BRIGHTSWIPE_ALERT_EMAIL and/or a Slack-style webhook in BRIGHTSWIPE_ALERT_WEBHOOK. Without them,
the jobs still run and report what they would have sent.
"""

import json
from datetime import datetime, timedelta, timezone
from os import environ
from pathlib import Path

import requests

import accounts
import job_boards
import workflow

ROOT = Path(__file__).resolve().parent
SAMPLE = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
APPLICATIONS = "/rest/v1/brightswipe_applications"
COSTS = "/rest/v1/brightswipe_metric_cost"
ALERTS = "/rest/v1/brightswipe_alerts"
RESEND = "https://api.resend.com/emails"
LOOKBACK = timedelta(days=7)


class NotifyError(RuntimeError):
    pass


def email_ready():
    return bool(environ.get("RESEND_API_KEY") and environ.get("BRIGHTSWIPE_EMAIL_FROM"))


def send_email(to, subject, text):
    if not email_ready():
        raise NotifyError("email isn't set up")
    try:
        response = requests.post(
            RESEND, timeout=10, headers={"Authorization": f"Bearer {environ['RESEND_API_KEY']}"},
            json={"from": environ["BRIGHTSWIPE_EMAIL_FROM"], "to": to if isinstance(to, list) else [to],
                  "subject": subject, "text": text},
        )
    except requests.RequestException:
        raise NotifyError("email service unreachable") from None
    if response.status_code >= 300:
        raise NotifyError(f"email service returned {response.status_code}")


def team_alert(subject, text):
    """Send to every team channel that's set up. Returns how many accepted it."""
    sent = 0
    recipients = [item.strip() for item in environ.get("BRIGHTSWIPE_ALERT_EMAIL", "").split(",") if item.strip()]
    if recipients and email_ready():
        try:
            send_email(recipients, subject, text)
            sent += 1
        except NotifyError:
            pass
    hook = environ.get("BRIGHTSWIPE_ALERT_WEBHOOK")
    if hook:
        try:
            if requests.post(hook, json={"text": f"*{subject}*\n{text}"}, timeout=10).status_code < 300:
                sent += 1
        except requests.RequestException:
            pass
    return sent


# Employers for any application, live or sample ---------------------------------------

def employer_lookup(live):
    employers = [*SAMPLE["employers"], *(live or {}).get("employers", [])]
    by_job = {job["id"]: (employer, job) for employer in employers for job in employer["jobs"]}

    def find(job_id):
        if job_id in by_job:
            return by_job[job_id]
        employer = next((item for item in employers if job_id.startswith(f"{item['id']}-")), None)
        return employer, None

    return find


# 1. Roles -----------------------------------------------------------------------------

def refresh_roles(now):
    live = job_boards.refresh(now)
    roles = sum(len(employer["jobs"]) for employer in live["employers"])
    return live, {"roles": roles, "fetched_at": live["fetched_at"], "unreachable": live["errors"]}


# 2. Missing confirmations --------------------------------------------------------------

def unconfirmed(now, live):
    """Email each student whose application has gone 24 hours without the employer's confirmation."""
    rows = accounts.supabase(
        "GET", APPLICATIONS, server=True,
        params={
            "confirmed_at": "is.null", "unconfirmed_notified_at": "is.null",
            "and": f"(approved_at.lte.{(now - workflow.CONFIRM_WINDOW).isoformat()},approved_at.gte.{(now - LOOKBACK).isoformat()})",
            "select": "id,user_id,job_id,job_title,employer_name,approved_at,created_at", "limit": "200",
        },
    )
    find = employer_lookup(live)
    report = {"checked": len(rows), "confirmed": 0, "emailed": 0, "not_sent": 0}
    for row in rows:
        employer, job = find(row["job_id"])
        status = workflow.delivery(row, employer, now)
        if status["status"] == "Confirmed":
            patch(row["id"], {"confirmed_at": status["at"].isoformat()})
            report["confirmed"] += 1
            continue
        if status["status"] != "Not confirmed":
            continue
        try:
            user = accounts.supabase("GET", f"/auth/v1/admin/users/{row['user_id']}", server=True)
            send_email(user["email"], *unconfirmed_message(row, employer, job))
        except (accounts.AccountError, NotifyError, KeyError, TypeError):
            report["not_sent"] += 1
            continue
        patch(row["id"], {"unconfirmed_notified_at": now.isoformat()})
        report["emailed"] += 1
    return report


def unconfirmed_message(row, employer, job):
    link = (job or {}).get("url") or (employer or {}).get("apply_url") or "the employer’s careers site"
    subject = f"{row['employer_name']} hasn’t confirmed your application yet"
    text = (
        f"You approved your application for {row['job_title']} at {row['employer_name']} through BrightSwipe, "
        f"and {row['employer_name']} hasn’t confirmed receiving it in the 24 hours since.\n\n"
        "Treat it as not received. To be safe, apply directly on the employer’s site before the deadline:\n"
        f"{link}\n\n"
        "You can see exactly what you approved under Applications in BrightSwipe.\n\n"
        "This is the only email BrightSwipe sends about this application."
    )
    return subject, text


def patch(application_id, changes):
    accounts.supabase(
        "PATCH", APPLICATIONS, server=True, params={"id": f"eq.{application_id}"},
        headers={"Prefer": "return=minimal"}, json=changes,
    )


# 3. Cost -------------------------------------------------------------------------------

def cost_limits():
    return float(environ.get("BRIGHTSWIPE_COST_ALERT_USD", "1.00")), float(environ.get("BRIGHTSWIPE_COST_ALERT_SHARE", "0.2"))


def costly(rows, limit, share, minimum_total=5.0):
    """Students over the monthly limit, or holding more than `share` of a month's spend once it's material."""
    total = sum(float(row["cost_usd"] or 0) for row in rows)
    flagged = []
    for row in rows:
        spent = float(row["cost_usd"] or 0)
        reasons = []
        if spent >= limit:
            reasons.append(f"${spent:.2f} this month, over the ${limit:.2f} limit")
        if total >= minimum_total and spent / total > share:
            reasons.append(f"{spent / total:.0%} of this month’s ${total:.2f}")
        if reasons:
            flagged.append({"user_id": row["user_id"], "cost_usd": round(spent, 4), "why": "; ".join(reasons)})
    return flagged


def cost_alerts(now):
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = accounts.supabase(
        "GET", COSTS, server=True, params={"month": f"eq.{month.isoformat()}", "select": "user_id,cost_usd,tailoring_requests"},
    )
    limit, share = cost_limits()
    fresh = []
    for item in costly(rows, limit, share):
        stored = accounts.supabase(
            "POST", ALERTS, server=True, params={"on_conflict": "kind,key"},
            headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            json={"kind": "cost", "key": f"{month:%Y-%m}:{item['user_id']}", "detail": item},
        )
        if stored:
            fresh.append(item)
    if fresh:
        lines = "\n".join(f"- student {item['user_id']}: {item['why']}" for item in fresh)
        team_alert(
            f"BrightSwipe AI cost alert ({len(fresh)} student{'s' if len(fresh) != 1 else ''})",
            f"{lines}\n\nEach student is capped by the tailoring limit in behaviors.json. "
            "See brightswipe_metric_cost for the month.",
        )
    return {"students_over": len(fresh)}


def run(now=None):
    """Run every job. One failing job doesn't stop the others; each reports what it did."""
    now = now or datetime.now(timezone.utc)
    report, live = {"ran_at": now.isoformat()}, None
    try:
        live, report["roles"] = refresh_roles(now)
    except Exception as error:  # noqa: BLE001 - report and carry on with the other jobs
        report["roles"] = {"error": type(error).__name__}
    if not accounts.configured():
        report["database"] = "not configured; emails and cost alerts skipped"
        return report
    for name, job in (("unconfirmed", lambda: unconfirmed(now, live)), ("cost", lambda: cost_alerts(now))):
        try:
            report[name] = job()
        except accounts.AccountError as error:
            report[name] = {"error": f"database {error.status}"}
    return report
