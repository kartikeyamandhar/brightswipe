"""Verified accounts, application history, and transactional email."""

from os import environ
from time import time
from urllib.parse import urlsplit
from uuid import UUID

import requests


STATUSES = ("Applied", "In review", "Interviewing", "Offer", "Rejected", "Withdrawn")
SUMMARY = "id,job_id,employer_name,job_title,created_at,tracking_status"


class AccountError(RuntimeError):
    def __init__(self, status=0):
        self.status = status
        super().__init__("The account or application service could not complete the request.")


def configured():
    needed = ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY")
    url = urlsplit(environ.get("SUPABASE_URL", ""))
    return url.scheme == "https" and bool(url.netloc) and all(environ.get(key) for key in needed)


def request_json(method, url, headers, **kwargs):
    try:
        response = requests.request(method, url, headers=headers, timeout=8, allow_redirects=False, **kwargs)
        if not 200 <= response.status_code < 300:
            raise AccountError(response.status_code)
        return response.json() if response.content else None
    except (requests.RequestException, ValueError):
        raise AccountError() from None


def supabase(method, path, *, account=None, server=False, headers=None, **kwargs):
    key = environ["SUPABASE_SECRET_KEY" if server else "SUPABASE_PUBLISHABLE_KEY"]
    request_headers = {"apikey": key, **(headers or {})}
    if account:
        request_headers["Authorization"] = f"Bearer {account['access_token']}"
    elif server and key.startswith("eyJ"):
        request_headers["Authorization"] = f"Bearer {key}"
    return request_json(method, f"{environ['SUPABASE_URL'].rstrip('/')}{path}", request_headers, **kwargs)


def send_link(email):
    supabase(
        "POST", "/auth/v1/otp",
        json={"email": email, "create_user": True},
    )


def verified_session(data):
    try:
        user = data["user"]
        if not user["email_confirmed_at"]:
            raise AccountError(401)
        return {
            "id": str(UUID(user["id"])),
            "email": user["email"],
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires_at": data.get("expires_at") or time() + int(data["expires_in"]),
        }
    except (KeyError, TypeError, ValueError):
        raise AccountError(401) from None


def verify_code(email, code):
    return verified_session(supabase("POST", "/auth/v1/verify", json={"email": email, "token": code, "type": "email"}))


def verify_link(access_token, refresh_token):
    if not isinstance(access_token, str) or not isinstance(refresh_token, str):
        raise AccountError(401)
    user = supabase("GET", "/auth/v1/user", account={"access_token": access_token})
    return verified_session({
        "user": user, "access_token": access_token, "refresh_token": refresh_token,
        "expires_at": time() + 300,
    })


def refresh_session(account):
    if time() + 45 < account["expires_at"]:
        return account
    data = supabase(
        "POST", "/auth/v1/token", params={"grant_type": "refresh_token"},
        json={"refresh_token": account["refresh_token"]},
    )
    return verified_session(data)


def sign_out(account):
    supabase("POST", "/auth/v1/logout", account=account, params={"scope": "local"})


def list_applications(account):
    return supabase(
        "GET", "/rest/v1/brightswipe_applications", account=account,
        params={"select": SUMMARY, "order": "created_at.desc", "user_id": f"eq.{account['id']}"},
    )


def receipt_number(row):
    return f"BS-{UUID(row['id']).hex[:8].upper()}"


def save_application(account, draft, employer_name):
    if draft["email"].casefold() != account["email"].casefold():
        raise AccountError(403)
    rows = supabase(
        "POST", "/rest/v1/brightswipe_applications", server=True,
        params={"on_conflict": "user_id,job_id"},
        headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
        json={
            "user_id": account["id"], "job_id": draft["job_id"],
            "employer_name": employer_name, "job_title": draft["job_title"],
        },
    )
    if rows:
        return rows[0], True
    rows = find_application(account, job_id=draft["job_id"])
    if not rows:
        raise AccountError()
    return rows[0], False


def find_application(account, *, application_id=None, job_id=None):
    params = {"user_id": f"eq.{account['id']}", "limit": "1"}
    if application_id is not None:
        params["id"] = f"eq.{application_id}"
    if job_id is not None:
        params["job_id"] = f"eq.{job_id}"
    return supabase("GET", "/rest/v1/brightswipe_applications", server=True, params=params)


def update_status(account, application_id, status):
    if status is not None and status not in STATUSES:
        raise ValueError("Unknown tracking status.")
    rows = supabase(
        "PATCH", "/rest/v1/brightswipe_applications", server=True,
        params={"id": f"eq.{application_id}", "user_id": f"eq.{account['id']}"},
        headers={"Prefer": "return=representation"}, json={"tracking_status": status},
    )
    if not rows:
        raise AccountError(404)


