"""Everything a screen needs from the current visit: state, clock, storage, and navigation."""

import json
from datetime import datetime, timedelta, timezone
from os import environ
from pathlib import Path

import streamlit as st

import accounts
import workflow
from store import DemoStore, SupabaseStore, empty_workspace

ROOT = Path(__file__).resolve().parent
# The sample catalog: fictional employers for the sample account and the evals. Its profile
# fields and common questions are shared with live roles.
CATALOG = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
QUESTIONS = CATALOG["questions"]
CHECK_RESULTS = json.loads((ROOT / "check_results.json").read_text(encoding="utf-8"))
STATE = "brightswipe"
ON_VERCEL = environ.get("VERCEL") == "1"
RESUME_LIMIT_MB = 3 if ON_VERCEL else 10
MAX_RESUMES = 5


def new_state(page="welcome"):
    return {
        "page": page, "workspace": empty_workspace(), "applications": None, "demo": {}, "clock_offset": 0,
    }


def state():
    if STATE not in st.session_state:
        st.session_state[STATE] = new_state()
    return st.session_state[STATE]


def reset(page="welcome", **extra):
    st.session_state.clear()
    st.session_state[STATE] = {**new_state(page), **extra}


def live_jobs():
    """Which roles this visit sees, from BRIGHTSWIPE_JOBS.

    live (default): signed-in students see live roles; the sample account keeps its fictional ones.
    sample: everyone sees the fictional roles, for moderated sessions. live-all: the sample account sees live roles too.
    """
    account = state().get("account")
    mode = environ.get("BRIGHTSWIPE_JOBS", "live")
    if not account or mode == "sample":
        return False
    return mode == "live-all" or not account.get("demo")


def catalog():
    if live_jobs():
        import job_boards

        return job_boards.live_catalog(CATALOG)
    return CATALOG


_INDEX = {}


def _index(source):
    """Employers and roles by id, rebuilt only when the catalog changes."""
    if _INDEX.get("source") is not source:
        employers_by_id = {item["id"]: item for item in source["employers"] if item["active"]}
        _INDEX.update(
            source=source, employers=employers_by_id,
            jobs={job["id"]: (employer, job) for employer in employers_by_id.values() for job in employer["jobs"]},
        )
    return _INDEX


def employers():
    return _index(catalog())["employers"]


def jobs():
    return _index(catalog())["jobs"]


def demo_enabled():
    """The sample account is on when sign-in isn't set up, or when the team turns it on."""
    return not accounts.configured() or environ.get("BRIGHTSWIPE_DEMO") == "1"


def check_enabled():
    """Checking an AI's writing stays off until it passes its gate, unless the team previews it."""
    return bool(CHECK_RESULTS["released"]) or environ.get("BRIGHTSWIPE_PREVIEW") == "1"


def now():
    return datetime.now(timezone.utc) + timedelta(seconds=state()["clock_offset"])


def go(page):
    current = state()
    if page == "profile" and current["page"] != "profile":
        current["profile_visit"] = current.get("profile_visit", 0) + 1
    current["page"] = page
    st.rerun()


def store(account=None):
    account = account or state()["account"]
    return DemoStore(account, state()["demo"]) if account.get("demo") else SupabaseStore(account)


def workspace():
    return state()["workspace"]


def profile():
    return workspace()["profile"]


def drafts():
    return workspace()["drafts"]


def persist(*, resumes_before=None):
    """Save the workspace. Returns False, with a notice, if it could not be saved.

    If another tab or device saved first, this visit reloads the saved version instead of
    overwriting it, and says so.
    """
    current = state()
    try:
        current["revision"] = store().save_workspace(workspace(), current.get("revision"))
        if resumes_before is not None:
            store().save_resumes(profile()["resumes"], resumes_before)
    except accounts.Conflict:
        reload_workspace()
        current["notice"] = (
            "You changed BrightSwipe in another tab or device, so this page loaded that version. "
            "Your last change here wasn’t saved. Make it again if you still want it."
        )
        st.rerun()
    except accounts.AccountError:
        st.toast("BrightSwipe couldn’t save your progress. It’s still here while this page stays open.")
        return False
    return True


def allowance(refresh=False):
    """This student's plan and 30-day allowances. Fetched once per visit; not kept if storage fails."""
    import plans

    current = state()
    if refresh or "allowance" not in current:
        try:
            subscription, referrals = store().subscription(), store().referrals()
        except accounts.AccountError:
            return {**plans.allowance(None, 0), "subscription": None, "referrals": {"invited": 0, "completed": 0}}
        current["allowance"] = {
            **plans.allowance(subscription, referrals["completed"]), "subscription": subscription, "referrals": referrals,
        }
    return current["allowance"]


def applications_left():
    """How many more applications fit in the 30-day cap, or None for no cap."""
    import plans

    cap = allowance()["applications"]
    return None if cap is None else max(0, cap - plans.applications_in_window(state()["applications"], now()))


def site_url():
    """The public address, for invite links and billing returns."""
    if environ.get("BRIGHTSWIPE_SITE_URL"):
        return environ["BRIGHTSWIPE_SITE_URL"].rstrip("/")
    try:
        url = st.context.url or ""
    except AttributeError:
        url = ""
    return url.split("?", 1)[0].rstrip("/") or "http://127.0.0.1:8501"


def reload_workspace():
    place = store()
    loaded = place.load_workspace()
    state().update(workspace=loaded, revision=place.revision)


def load_account(account):
    """Open a signed-in student's workspace and drop anything that no longer exists.

    The account is set only after everything loads. A half-loaded account would show an
    empty profile, and saving that would replace the student's real one.
    """
    from matching import is_open

    current = state()
    place = store(account)
    loaded, rows = place.load_workspace(), place.list_applications()
    current.update(account=account, workspace=loaded, applications=rows, revision=place.revision)
    confirm_arrivals(rows)
    done = completed_jobs()
    resumes = {item["id"] for item in profile()["resumes"]} if profile() else set()
    for job_id, draft in list(drafts().items()):
        if (
            job_id not in jobs() or job_id in done or not is_open(jobs()[job_id][1], now().date())
            or draft["base_resume"] not in resumes
        ):
            drafts().pop(job_id)


def load_applications():
    """Fetch applications and store any employer confirmation that has arrived since."""
    rows = store().list_applications()
    state()["applications"] = rows
    confirm_arrivals(rows)
    return rows


def confirm_arrivals(rows):
    for row in rows:
        if row.get("confirmed_at"):
            continue
        status = workflow.delivery(row, employer_of(row["job_id"]), now())
        if status["status"] == "Confirmed":
            try:
                store().update_application(row["id"], confirmed_at=status["at"].isoformat())
            except accounts.AccountError:
                continue  # Tried again the next time applications load.
            row["confirmed_at"] = status["at"].isoformat()


def employer_of(job_id):
    """The employer for a role, even after the role has closed and left the feed."""
    if job_id in jobs():
        return jobs()[job_id][0]
    return next((item for key, item in employers().items() if job_id.startswith(f"{key}-")), None)


def open_job(job_id):
    """The employer and role for a screen, or back to the feed with a note if the role has closed."""
    if job_id in jobs():
        return jobs()[job_id]
    drafts().pop(job_id, None)
    persist()
    state()["notice"] = "That role is no longer listed by the employer, so its draft was removed."
    go("feed")


def completed_jobs():
    return {row["job_id"] for row in state()["applications"] or []}


def base_resume(draft):
    return next((item for item in profile()["resumes"] if item["id"] == draft["base_resume"]), None)


def resume_bytes(draft):
    """The exact file on this application. Tailored files are rebuilt and checked against their hash."""
    import tailoring

    base = base_resume(draft)
    if not draft["resume"].get("job_id"):
        return base["content"]
    _, job = jobs()[draft["job_id"]]
    accepted = accepted_edits(draft)
    built = tailoring.tailored_file(base, accepted, draft["confirmations"], employer_of(job["id"])["name"], job)
    if built["sha256"] != draft["resume"]["sha256"]:
        raise ValueError("The tailored résumé no longer matches what was reviewed.")
    return built["content"]


def suggestions(draft):
    import tailoring

    rewrites = draft.get("rewrites") or {}
    proposed = rewrites.get("items") if rewrites.get("resume") == draft["base_resume"] else None
    return tailoring.suggest(base_resume(draft)["lines"], jobs()[draft["job_id"]][1], draft["confirmations"], proposed)


def accepted_edits(draft):
    return [item for item in suggestions(draft) if draft["decisions"].get(item["id"]) == "accept"]


def resume_reference(item):
    """A résumé without its file bytes, with lines ready to display."""
    from resume import parse

    reference = {key: value for key, value in item.items() if key != "content"}
    if reference["lines"] and isinstance(reference["lines"][0], str):
        reference["lines"] = [{"text": line["text"], "role": line["role"]} for line in parse(reference["lines"])]
    return reference
