"""Buying credits with a one-time Stripe Checkout payment.

The server decides everything that matters: which payment amounts are allowed and how many
credits each one buys. The browser only says which package it wants (by amount); anything else
it sends is ignored.

Credits are added only after Stripe confirms the payment, and each Checkout Session can add
credits once (see users.credit_purchase). Fulfilment runs from two places, either of which is
enough on its own:
  - when the buyer returns from Checkout (confirm_return), which works without any webhook;
  - from the Stripe webhook (checkout.session.completed), if STRIPE_WEBHOOK_SECRET is set.

Pricing: the payment platform takes $0.30 + 3% of each payment, so a payment of P cents adds
round((P - 30) * 0.97) credits (1 credit = 1 cent of what reaches us).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import stripe

from . import users
from .config import Settings

# Allowed payment amounts, in cents. Must match the packages offered in app.html.
PACKAGES_CENTS = (100, 500, 1000)
FEE_FIXED_CENTS = 30
FEE_RATE = Decimal("0.03")
KIND = "essay-doctor-credits"


class CreditError(Exception):
    """A problem the user can be told about."""


def credits_for(amount_cents: int) -> int:
    after_fee = (Decimal(amount_cents) - FEE_FIXED_CENTS) * (1 - FEE_RATE)
    return int(after_fee.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def configured(s: Settings) -> bool:
    return bool(s.stripe_secret_key)


def _plain(obj) -> dict:
    """Stripe objects as plain dicts (newer stripe-python objects don't support .get())."""
    if obj is None:
        return {}
    return obj.to_dict() if hasattr(obj, "to_dict") else dict(obj)


# Pages a buyer can be sent back to after Checkout. Only these; the browser picks a key, not a URL.
RETURN_PAGES = {"app": "/app.html", "workspace": "/workspace.html"}


def create_checkout(s: Settings, user: dict, amount_cents: int, return_to: str = "app") -> str:
    """Stripe Checkout URL for one credit package. return_to is a key of RETURN_PAGES."""
    if amount_cents not in PACKAGES_CENTS:
        raise CreditError("That credit package isn't available.")
    uid = user.get("userId")
    if not uid:
        raise CreditError("Please sign in again before buying credits.")
    credits = credits_for(amount_cents)
    page = s.base_url.rstrip("/") + RETURN_PAGES.get(return_to, RETURN_PAGES["app"])
    metadata = {"kind": KIND, "user_id": uid, "credits": str(credits), "amount_cents": str(amount_cents)}
    session = stripe.checkout.Session.create(
        mode="payment",
        line_items=[{
            "quantity": 1,
            "price_data": {
                "currency": "usd",
                "unit_amount": amount_cents,
                "product_data": {
                    "name": f"{credits:,} Essay.Doctor credits",
                    "description": "Credits are non-refundable. The payment platform keeps $0.30 + 3%.",
                },
            },
        }],
        client_reference_id=uid,
        customer_email=user.get("email") or None,
        metadata=metadata,
        payment_intent_data={"metadata": metadata},
        success_url=f"{page}?credits=success&session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{page}?credits=cancelled",
        api_key=s.stripe_secret_key,
    )
    return session.url


def fulfill(session: dict) -> dict:
    """Add the credits for a completed Checkout Session, at most once.

    Returns {"added": credits, "duplicate": bool}, or {"added": 0, "pending": True} while the
    payment hasn't cleared. Raises CreditError if the session isn't a valid credit purchase.
    """
    metadata = session.get("metadata") or {}
    if metadata.get("kind") != KIND or session.get("mode") != "payment":
        raise CreditError("That payment isn't an Essay.Doctor credit purchase.")
    if session.get("payment_status") != "paid":
        return {"added": 0, "pending": True}
    amount = session.get("amount_total")
    if session.get("currency") != "usd" or amount not in PACKAGES_CENTS:
        raise CreditError("That payment doesn't match a credit package.")
    uid = session.get("client_reference_id")
    if not uid or uid != metadata.get("user_id"):
        raise CreditError("That payment isn't linked to an account.")
    # Recompute from what was actually paid; never trust the stored credit count.
    credits = credits_for(amount)
    created = users.credit_purchase(uid, session["id"], credits, amount, session.get("payment_intent"))
    return {"added": credits, "duplicate": not created}


def confirm_return(s: Settings, user: dict, session_id: str) -> dict:
    """Called when the buyer comes back from Checkout: check with Stripe, then fulfil."""
    if not session_id or not session_id.startswith("cs_"):
        raise CreditError("Missing payment reference.")
    session = _plain(stripe.checkout.Session.retrieve(session_id, api_key=s.stripe_secret_key))
    if session.get("client_reference_id") != user.get("userId"):
        raise CreditError("That payment belongs to a different account.")
    return fulfill(session)


def handle_webhook(s: Settings, payload: bytes, signature: str) -> None:
    """Verify a Stripe webhook and fulfil completed credit purchases."""
    event = stripe.Webhook.construct_event(payload, signature, s.stripe_webhook_secret)
    if event["type"] in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        session = _plain(event["data"]["object"])
        if (session.get("metadata") or {}).get("kind") == KIND:
            fulfill(session)
