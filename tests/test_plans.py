import hmac
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest

import accounts
import plans
from store import referral_counts

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_the_pilot_is_free_and_uncapped(monkeypatch):
    monkeypatch.delenv("BRIGHTSWIPE_BILLING", raising=False)
    plan = plans.allowance({"plan": "pro", "status": "active"}, 0)
    assert plan["plan"] == "pilot" and plan["applications"] is None and plan["tailoring"] == plans.TAILORING


def test_free_has_a_cap_and_no_tailoring_until_pro(monkeypatch):
    monkeypatch.setenv("BRIGHTSWIPE_BILLING", "on")
    assert plans.allowance(None, 0) | {} == {**plans.allowance(None, 0), "plan": "free", "tailoring": 0}
    assert plans.allowance({"plan": "pro", "status": "active"}, 0)["plan"] == "pro"
    assert plans.allowance({"plan": "pro", "status": "canceled"}, 0)["plan"] == "free"


def test_each_finished_invite_adds_tailoring_up_to_the_limit(monkeypatch):
    monkeypatch.setenv("BRIGHTSWIPE_BILLING", "on")
    assert plans.allowance(None, 1)["tailoring"] == plans.REFERRAL_BONUS
    assert plans.allowance(None, 99)["tailoring"] == plans.REFERRAL_BONUS * plans.MAX_REFERRALS


def test_only_the_last_30_days_count_toward_the_cap():
    rows = [{"approved_at": (NOW - timedelta(days=days)).isoformat(), "created_at": ""} for days in (1, 29, 31)]
    assert plans.applications_in_window(rows, NOW) == 2


def test_referral_counts_split_invites_from_finished_ones():
    rows = [
        {"referrer_id": "me", "referred_id": "a", "completed_at": "x"},
        {"referrer_id": "me", "referred_id": "b", "completed_at": None},
        {"referrer_id": "c", "referred_id": "me", "completed_at": "y"},
    ]
    assert referral_counts(rows, "me") == {"invited": 2, "completed": 2}


def signed(payload, secret="whsec", stamp=None):
    stamp = stamp or int(NOW.timestamp())
    signature = hmac.new(secret.encode(), f"{stamp}.".encode() + payload, sha256).hexdigest()
    return f"t={stamp},v1={signature}"


def test_stripe_signatures_are_checked():
    body = b'{"type": "x"}'
    assert plans.verify_signature(body, signed(body), "whsec", now=NOW.timestamp())
    assert not plans.verify_signature(body + b" ", signed(body), "whsec", now=NOW.timestamp())
    assert not plans.verify_signature(body, signed(body, "other"), "whsec", now=NOW.timestamp())
    assert not plans.verify_signature(body, signed(body), "whsec", now=NOW.timestamp() + 3600)
    assert not plans.verify_signature(body, "", "whsec")


@pytest.fixture
def supabase(monkeypatch):
    calls = []
    monkeypatch.setattr(accounts, "supabase", lambda *args, **kwargs: calls.append((args, kwargs)))
    return calls


def test_a_completed_checkout_makes_the_student_pro(supabase):
    event = {"type": "checkout.session.completed", "data": {"object": {
        "mode": "subscription", "client_reference_id": "u1", "customer": "cus_1", "subscription": "sub_1",
    }}}
    assert plans.record_event(event)
    (method, path), kwargs = supabase[0]
    assert method == "POST" and kwargs["json"]["user_id"] == "u1" and kwargs["json"]["plan"] == "pro"


def test_a_cancelled_subscription_is_recorded(supabase):
    event = {"type": "customer.subscription.deleted", "data": {"object": {
        "id": "sub_1", "status": "canceled", "metadata": {"user_id": "u1"}, "current_period_end": 1798761600,
    }}}
    assert plans.record_event(event)
    (method, _), kwargs = supabase[0]
    assert method == "PATCH" and kwargs["params"] == {"user_id": "eq.u1"} and kwargs["json"]["status"] == "canceled"


def test_other_events_change_nothing(supabase):
    assert not plans.record_event({"type": "invoice.paid", "data": {"object": {}}})
    assert supabase == []
