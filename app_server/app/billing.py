"""$1.99/month membership through Stripe, with no database.

Stripe is the record of who is a member: a user's Stripe customer is found by their sign-in
email, and they are a member while that customer has an active (or trialing) subscription to
STRIPE_PRICE_ID. Subscribing uses Stripe Checkout; managing and cancelling use the Stripe-hosted
Customer Portal.

Settings: STRIPE_SECRET_KEY, STRIPE_PRICE_ID (the recurring $1.99/month price).
"""
from __future__ import annotations

from datetime import datetime, timezone

import stripe

from .config import Settings

MEMBER_STATUSES = {"active", "trialing"}


class BillingError(Exception):
    """A problem the user can be told about (shown as the response message)."""


def configured(s: Settings) -> bool:
    return bool(s.stripe_secret_key and s.stripe_price_id)


def test_mode(s: Settings) -> bool:
    return s.stripe_secret_key.startswith(("sk_test_", "rk_test_"))


def _find_customer(s: Settings, email: str) -> stripe.Customer | None:
    found = stripe.Customer.list(email=email, limit=1, api_key=s.stripe_secret_key)
    return found.data[0] if found.data else None


def _period_end(sub: dict) -> int | None:
    # Newer Stripe API versions keep the period on each subscription item.
    end = sub.get("current_period_end")
    if end is None:
        items = (sub.get("items") or {}).get("data") or []
        end = items[0].get("current_period_end") if items else None
    return end


def _iso(ts: int | None) -> str | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat() if ts else None


def membership(s: Settings, email: str | None) -> dict:
    """{member, status, renewsOn, endsOn} for the signed-in user."""
    none = {"member": False, "status": None, "renewsOn": None, "endsOn": None}
    if not email:
        return none
    customer = _find_customer(s, email)
    if not customer:
        return none
    subs = stripe.Subscription.list(customer=customer.id, price=s.stripe_price_id, status="all",
                                    limit=10, api_key=s.stripe_secret_key)
    # Plain dicts: newer stripe-python objects don't support .get().
    subs = [x.to_dict() if hasattr(x, "to_dict") else dict(x) for x in subs.data]
    current = next((x for x in subs if x.get("status") in MEMBER_STATUSES), None)
    if not current:
        latest = subs[0].get("status") if subs else None
        return {**none, "status": latest}
    end = _iso(_period_end(current))
    cancelling = bool(current.get("cancel_at_period_end") or current.get("cancel_at"))
    return {"member": True, "status": current["status"],
            "renewsOn": None if cancelling else end, "endsOn": end if cancelling else None}


def create_checkout(s: Settings, user: dict) -> str:
    """Stripe Checkout URL for the $1.99/month subscription."""
    email = user.get("email")
    if not email:
        raise BillingError("Your account has no email address, so we can't set up billing.")
    if membership(s, email)["member"]:
        raise BillingError("You're already a member.")
    customer = _find_customer(s, email)  # reuse, so one person doesn't get several Stripe customers
    base = s.base_url.rstrip("/")
    session = stripe.checkout.Session.create(
        mode="subscription",
        line_items=[{"price": s.stripe_price_id, "quantity": 1}],
        customer=customer.id if customer else None,
        customer_email=None if customer else email,
        client_reference_id=user.get("id"),
        subscription_data={"metadata": {"user_id": user.get("id") or "", "app": "essay.doctor"}},
        allow_promotion_codes=True,
        success_url=f"{base}/dashboard.html?membership=success",
        cancel_url=f"{base}/dashboard.html?membership=cancelled",
        api_key=s.stripe_secret_key,
    )
    return session.url


def create_portal(s: Settings, user: dict) -> str:
    """Stripe Customer Portal URL, where the user can cancel or update their card."""
    customer = _find_customer(s, user.get("email") or "") if user.get("email") else None
    if not customer:
        raise BillingError("We couldn't find a membership for your account.")
    session = stripe.billing_portal.Session.create(
        customer=customer.id, return_url=f"{s.base_url.rstrip('/')}/dashboard.html",
        api_key=s.stripe_secret_key)
    return session.url
