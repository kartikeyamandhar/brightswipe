"""Email sign-in and the Supabase HTTP client."""

from base64 import urlsafe_b64decode
from json import loads
from os import environ
from re import fullmatch
from time import time
from urllib.parse import urlsplit
from uuid import UUID

import requests


STATUSES = ("Applied", "In review", "Interviewing", "Offer", "Rejected", "Withdrawn")


class AccountError(RuntimeError):
    def __init__(self, status=0):
        self.status = status
        super().__init__("The account or application service could not complete the request.")


class Conflict(AccountError):
    """Someone saved from another tab or device since this one loaded."""

    def __init__(self):
        super().__init__(409)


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


def token_expiry(access_token):
    """When a token Supabase just accepted expires. Falls back to a short life."""
    try:
        payload = access_token.split(".")[1]
        return float(loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return time() + 300


def verify_link(access_token, refresh_token):
    if not isinstance(access_token, str) or not isinstance(refresh_token, str):
        raise AccountError(401)
    user = supabase("GET", "/auth/v1/user", account={"access_token": access_token})
    return verified_session({
        "user": user, "access_token": access_token, "refresh_token": refresh_token,
        "expires_at": token_expiry(access_token),
    })


def renew(refresh_token):
    return verified_session(supabase(
        "POST", "/auth/v1/token", params={"grant_type": "refresh_token"},
        json={"refresh_token": refresh_token},
    ))


def refresh_session(account):
    if time() + 45 < account["expires_at"]:
        return account
    return renew(account["refresh_token"])


def restore_session(access_token, refresh_token):
    """Resume a session kept in this browser, renewing it if the access token has expired."""
    if access_token:
        try:
            return verify_link(access_token, refresh_token)
        except AccountError as error:
            if error.status not in {401, 403}:
                raise
    return renew(refresh_token)


def allowed_email(email):
    """Check the address, and the pilot's university domains when they are configured."""
    if len(email) > 254 or not fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return False, "Enter a valid email address."
    domains = [item.strip().casefold() for item in environ.get("BRIGHTSWIPE_EMAIL_DOMAINS", "").split(",") if item.strip()]
    host = email.rsplit("@", 1)[1].casefold()
    if domains and not any(host == domain.lstrip(".@") or host.endswith("." + domain.lstrip(".@")) for domain in domains):
        return False, "Use your university email address. The pilot is open to students at participating schools."
    return True, ""


def delete_user(account):
    """Remove the sign-in and, by cascade, every row that belongs to it."""
    supabase("DELETE", f"/auth/v1/admin/users/{account['id']}", server=True)


def sign_out(account):
    supabase("POST", "/auth/v1/logout", account=account, params={"scope": "local"})


def receipt_number(row):
    return f"BS-{UUID(row['id']).hex[:8].upper()}"
