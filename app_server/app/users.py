"""Cosmos DB user profiles for the authenticated application users."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache

from azure.cosmos import CosmosClient, exceptions

from .config import get_settings


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def user_id(identity: dict) -> str:
    """Build an app identity that cannot collide across providers or tenants."""
    return f"{identity['provider']}:{identity.get('tenant') or 'unknown'}:{identity['id']}"


@lru_cache
def _container():
    settings = get_settings()
    if not settings.cosmos_endpoint or not settings.cosmos_key:
        return None
    client = CosmosClient(settings.cosmos_endpoint, credential=settings.cosmos_key)
    database = client.get_database_client(settings.cosmos_database)
    return database.get_container_client(settings.cosmos_users_container)


DOCTORS = ("resident", "fellow", "attending", "chief")
DEFAULT_DOCTOR = "resident"


def get_doctor(profile: dict) -> str:
    """The doctor the user picked. Profiles created before this field existed use the default."""
    value = profile.get("doctor")
    return value if value in DOCTORS else DEFAULT_DOCTOR


def set_doctor(identity: dict, doctor: str) -> None:
    if doctor not in DOCTORS:
        raise ValueError("unknown doctor")
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    uid = identity.get("userId") or user_id(identity)
    container.patch_item(
        item=uid, partition_key=uid,
        patch_operations=[{"op": "set", "path": "/doctor", "value": doctor}],
    )


def ensure_profile(identity: dict) -> dict:
    """Create the profile on first login, or refresh identity fields on later logins."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")

    uid = user_id(identity)
    timestamp = now()
    try:
        profile = container.read_item(item=uid, partition_key=uid)
    except exceptions.CosmosResourceNotFoundError:
        profile = {
            "id": uid,
            "userId": uid,
            "provider": identity["provider"],
            "tenant": identity.get("tenant"),
            "subject": identity["id"],
            "email": identity.get("email"),
            "name": identity.get("name"),
            "creditBalance": 1000,
            "doctor": DEFAULT_DOCTOR,
            "createdAt": timestamp,
            "lastLoginAt": timestamp,
        }
        return container.create_item(profile)

    return container.patch_item(
        item=uid,
        partition_key=uid,
        patch_operations=[
            {"op": "set", "path": "/email", "value": identity.get("email")},
            {"op": "set", "path": "/name", "value": identity.get("name")},
            {"op": "set", "path": "/lastLoginAt", "value": timestamp},
        ],
    )


def credit_purchase(uid: str, session_id: str, credits: int, amount_cents: int,
                    payment_intent: str | None) -> bool:
    """Record a paid credit purchase and add its credits, at most once per Checkout Session.

    The purchase record lives in the same container and partition as the user's profile, so both
    writes run as one transactional batch: either the record is created and the balance goes up,
    or neither happens. A second call for the same session fails on the record's id and changes
    nothing. Returns True if credits were added now, False if this session was already credited.
    """
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    record = {
        "id": f"purchase:{session_id}",
        "userId": uid,
        "type": "creditPurchase",
        "credits": credits,
        "amountCents": amount_cents,
        "stripeSessionId": session_id,
        "stripePaymentIntentId": payment_intent,
        "createdAt": now(),
    }
    operations = [
        ("create", (record,)),
        ("patch", (uid, [{"op": "incr", "path": "/creditBalance", "value": credits}])),
    ]
    try:
        container.execute_item_batch(batch_operations=operations, partition_key=uid)
        return True
    except exceptions.CosmosBatchOperationError as e:
        responses = getattr(e, "operation_responses", None) or []
        index = getattr(e, "error_index", None)
        status = responses[index].get("statusCode") if index is not None and index < len(responses) else None
        if index == 0 and status == 409:  # purchase record already exists: already credited
            return False
        raise


class InsufficientCredits(Exception):
    """The balance is lower than the cost. .balance is the current balance (None if unknown)."""

    def __init__(self, balance):
        super().__init__("insufficient credits")
        self.balance = balance


def charge_credits(identity: dict, cost: int) -> int:
    """Take `cost` credits, only if the balance covers it. Returns the new balance.

    One conditional patch: Cosmos applies the decrement only when creditBalance >= cost, so two
    requests at once can't spend the same credits twice. Raises InsufficientCredits otherwise.
    """
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    cost = int(cost)
    if cost <= 0:
        raise ValueError("cost must be positive")
    uid = identity.get("userId") or user_id(identity)
    try:
        updated = container.patch_item(
            item=uid, partition_key=uid,
            patch_operations=[{"op": "incr", "path": "/creditBalance", "value": -cost}],
            filter_predicate=f"FROM c WHERE c.creditBalance >= {cost}",
        )
    except exceptions.CosmosHttpResponseError as e:
        if e.status_code == 412:  # the filter didn't match: not enough credits
            try:
                balance = container.read_item(item=uid, partition_key=uid).get("creditBalance")
            except exceptions.CosmosHttpResponseError:
                balance = None
            raise InsufficientCredits(balance) from e
        raise
    return updated.get("creditBalance")


def refund_credits(identity: dict, amount: int) -> int:
    """Give back credits taken by charge_credits (e.g. the processing failed). Returns the new balance."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    uid = identity.get("userId") or user_id(identity)
    updated = container.patch_item(
        item=uid, partition_key=uid,
        patch_operations=[{"op": "incr", "path": "/creditBalance", "value": int(amount)}],
    )
    return updated.get("creditBalance")


def list_purchases(uid: str, limit: int = 100) -> list[dict]:
    """This user's credit purchases, newest first. Reads only the user's own partition."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    query = ("SELECT TOP @limit c.credits, c.amountCents, c.createdAt FROM c "
             "WHERE c.type = 'creditPurchase' AND c.userId = @uid ORDER BY c.createdAt DESC")
    return list(container.query_items(
        query=query,
        parameters=[{"name": "@uid", "value": uid}, {"name": "@limit", "value": limit}],
        partition_key=uid,
    ))


def get_profile(identity: dict) -> dict:
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    uid = identity.get("userId") or user_id(identity)
    return container.read_item(item=uid, partition_key=uid)
