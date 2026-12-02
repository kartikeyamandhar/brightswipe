"""Plans, monthly allowances, referral bonuses, and Stripe billing.

During the pilot BrightSwipe is free: BRIGHTSWIPE_BILLING is unset and every student has the
pilot allowance. With BRIGHTSWIPE_BILLING=on, students start on Free (a monthly cap on
applications, no résumé tailoring) and can subscribe to Pro (a higher cap plus tailoring)
through Stripe Checkout. Each classmate a student invites who approves a first application
gives both of them extra tailoring requests.
"""

import hmac
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from os import environ

import requests

import accounts
from matching import BEHAVIORS

WINDOW = timedelta(days=30)
TAILORING = BEHAVIORS["limits"]["tailoring_per_month"]
PLANS = {
    "pilot": {"name": "Pilot", "applications": None, "tailoring": TAILORING},
    "free": {"name": "Free", "applications": 10, "tailoring": 0},
    "pro": {"name": "Pro", "applications": 60, "tailoring": TAILORING},
}
REFERRAL_BONUS, MAX_REFERRALS = 10, 5
ACTIVE = {"active", "trialing", "past_due"}
STRIPE = "https://api.stripe.com/v1"


class BillingError(RuntimeError):
    pass


def billing_on():
    return environ.get("BRIGHTSWIPE_BILLING") == "on"


def checkout_ready():
    return billing_on() and bool(environ.get("STRIPE_SECRET_KEY") and environ.get("STRIPE_PRICE_ID"))


def plan_of(subscription):
    if not billing_on():
        return "pilot"
    if subscription and subscription.get("plan") == "pro" and subscription.get("status") in ACTIVE:
        return "pro"
    return "free"


def allowance(subscription, referrals_completed):
    """What this student may use in any 30 days. None means no cap."""
    plan = plan_of(subscription)
    bonus = REFERRAL_BONUS * min(referrals_completed, MAX_REFERRALS)
    return {
        "plan": plan, "name": PLANS[plan]["name"], "applications": PLANS[plan]["applications"],
        "tailoring": PLANS[plan]["tailoring"] + bonus, "bonus": bonus,
    }


def applications_in_window(rows, now):
    return sum(
        1 for row in rows or []
        if now - _time(row.get("approved_at") or row["created_at"]) < WINDOW
    )


def _time(text):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# Stripe ---------------------------------------------------------------------------

def _stripe(path, data):
    try:
        response = requests.post(
            f"{STRIPE}{path}", data=data, timeout=10,
            headers={"Authorization": f"Bearer {environ['STRIPE_SECRET_KEY']}"},
        )
        if response.status_code >= 300:
            raise BillingError(response.status_code)
        return response.json()
    except (requests.RequestException, ValueError, KeyError):
        raise BillingError() from None


def checkout_url(account, return_url):
    """A Stripe Checkout page for Pro. The webhook records the subscription when it completes."""
    session = _stripe("/checkout/sessions", {
        "mode": "subscription", "line_items[0][price]": environ["STRIPE_PRICE_ID"], "line_items[0][quantity]": 1,
        "success_url": f"{return_url}?billing=done", "cancel_url": return_url,
        "client_reference_id": account["id"], "customer_email": account["email"],
        "subscription_data[metadata][user_id]": account["id"], "metadata[user_id]": account["id"],
    })
    return session["url"]


def portal_url(customer_id, return_url):
    return _stripe("/billing_portal/sessions", {"customer": customer_id, "return_url": return_url})["url"]


def verify_signature(payload, header, secret, now=None, tolerance=300):
    """Check Stripe's signature header (t=…,v1=…) on the raw request body."""
    parts = {}
    for item in (header or "").split(","):
        key, _, value = item.partition("=")
        parts.setdefault(key.strip(), []).append(value.strip())
    try:
        stamp = int(parts["t"][0])
    except (KeyError, ValueError):
        return False
    if abs((now or datetime.now(timezone.utc).timestamp()) - stamp) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + payload, sha256).hexdigest()
    return any(hmac.compare_digest(expected, signature) for signature in parts.get("v1", []))


SUBSCRIPTIONS = "/rest/v1/brightswipe_subscriptions"


def record_event(event):
    """Store what a Stripe event says about a student's subscription. Returns True if it changed anything."""
    kind, data = event.get("type"), (event.get("data") or {}).get("object") or {}
    if kind == "checkout.session.completed":
        user = data.get("client_reference_id") or (data.get("metadata") or {}).get("user_id")
        if not user or data.get("mode") != "subscription":
            return False
        row = {
            "user_id": user, "plan": "pro", "status": "active", "stripe_customer_id": data.get("customer"),
            "stripe_subscription_id": data.get("subscription"), "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        accounts.supabase(
            "POST", SUBSCRIPTIONS, server=True, params={"on_conflict": "user_id"},
            headers={"Prefer": "resolution=merge-duplicates,return=minimal"}, json=row,
        )
        return True
    if kind in {"customer.subscription.updated", "customer.subscription.deleted"}:
        ends = data.get("current_period_end") or ((data.get("items") or {}).get("data") or [{}])[0].get("current_period_end")
        changes = {
            "status": "canceled" if kind.endswith("deleted") else data.get("status"),
            "current_period_end": datetime.fromtimestamp(ends, timezone.utc).isoformat() if ends else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        user = (data.get("metadata") or {}).get("user_id")
        params = {"user_id": f"eq.{user}"} if user else {"stripe_subscription_id": f"eq.{data.get('id')}"}
        accounts.supabase("PATCH", SUBSCRIPTIONS, server=True, params=params, headers={"Prefer": "return=minimal"}, json=changes)
        return True
    return False
