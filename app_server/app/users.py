"""Cosmos DB user profiles for the authenticated application users."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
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


def purchase_report(days: int, limit: int = 5, include_test: bool = False, email: str = "") -> dict:
    """Admin totals over every user's purchases, for the last `days` days and for all time.
    Payments made with a Stripe test key (session ids "cs_test_...") are counted apart, not as money."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    rows = container.query_items(
        query=("SELECT c.userId, c.amountCents, c.credits, c.createdAt, c.stripeSessionId FROM c "
               "WHERE c.type = 'creditPurchase'"),
        enable_cross_partition_query=True,
    )
    since = datetime.now(timezone.utc) - timedelta(days=days)
    wanted = None  # user ids to keep; None = everyone
    if email:
        wanted = {p["id"] for p in container.query_items(
            query="SELECT c.id FROM c WHERE IS_DEFINED(c.provider) AND CONTAINS(c.email, @email, true)",
            parameters=[{"name": "@email", "value": email}],
            enable_cross_partition_query=True,
        )}

    def empty() -> dict:
        return {"users": set(), "payments": 0, "amountCents": 0, "netCents": 0, "credits": 0}

    def add(total: dict, row: dict) -> None:
        total["users"].add(row.get("userId"))
        total["payments"] += 1
        amount = int(row.get("amountCents") or 0)
        total["amountCents"] += amount
        # What reaches us: an estimate with the fee the site quotes, $0.30 + 3% per payment.
        total["netCents"] += max(0, round((amount - 30) * 0.97))
        total["credits"] += int(row.get("credits") or 0)

    period, all_time, payers, test_payments = empty(), empty(), {}, 0
    now_utc, length, count = datetime.now(timezone.utc), timedelta(days=days), 20
    paid = [0] * count  # cents per period of `days` days, [0] ending now
    for row in rows:
        if wanted is not None and row.get("userId") not in wanted:
            continue
        if str(row.get("stripeSessionId", "")).startswith("cs_test_"):
            test_payments += 1
            if not include_test:
                continue
        add(all_time, row)
        try:
            created = datetime.fromisoformat(str(row.get("createdAt")).replace("Z", "+00:00"))
        except ValueError:
            continue
        created = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
        ago = max(0, int((now_utc - created) / length))
        if ago < count:
            paid[ago] += int(row.get("amountCents") or 0)
        if created >= since:
            add(period, row)
            # The top payers are ranked on what they paid in this period.
            payer = payers.setdefault(row.get("userId"), {**empty(), "last": ""})
            add(payer, row)
            payer["last"] = max(payer["last"], row.get("createdAt") or "")

    top = sorted(payers.items(), key=lambda kv: -kv[1]["amountCents"])[:limit]
    emails = {}
    if top:
        emails = {p["id"]: p.get("email") for p in container.query_items(
            query="SELECT c.id, c.email FROM c WHERE ARRAY_CONTAINS(@ids, c.id)",
            parameters=[{"name": "@ids", "value": [uid for uid, _ in top]}],
            enable_cross_partition_query=True,
        )}
    done = lambda t: {**t, "users": len(t["users"])}
    # The running total includes everything paid before the first period shown.
    series, running = [], all_time["amountCents"] - sum(paid)
    for ago in range(count - 1, -1, -1):  # oldest first
        running += paid[ago]
        series.append({"end": (now_utc - length * ago).isoformat(), "amountCents": paid[ago], "totalCents": running})
    return {
        "days": days, "period": done(period), "allTime": done(all_time), "testPayments": test_payments,
        "series": series,
        "payers": [{"email": emails.get(uid) or uid, "payments": t["payments"], "amountCents": t["amountCents"], "netCents": t["netCents"],
                    "credits": t["credits"], "last": t["last"]} for uid, t in top],
    }


def user_report(days: int, acted: set[tuple[str, int]], count: int = 20) -> dict:
    """Admin user counts for the last `count` periods of `days` days, the last one ending now.

    Total is everyone with a profile by the end of a period. Active means the user first signed in, last signed
    in, or did something (`acted`: (user id, periods ago) from the activity log) in the period. Profiles keep
    only the latest sign-in, so older periods can miss people who only signed in."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    now_utc = datetime.now(timezone.utc)
    length = timedelta(days=days)

    def periods_ago(value) -> int | None:
        try:
            when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        if not when.tzinfo:
            when = when.replace(tzinfo=timezone.utc)
        return max(0, int((now_utc - when) / length))

    active: list[set] = [set() for _ in range(count)]
    for uid, ago in acted:
        if ago < count:
            active[ago].add(uid)
    created = []  # periods ago each user joined (None: unknown, counted as always there)
    for row in container.query_items(
            query="SELECT c.id, c.createdAt, c.lastLoginAt FROM c WHERE IS_DEFINED(c.provider)",
            enable_cross_partition_query=True):
        joined = periods_ago(row.get("createdAt"))
        created.append(joined)
        for ago in (joined, periods_ago(row.get("lastLoginAt"))):
            if ago is not None and ago < count:
                active[ago].add(row.get("id"))
    series = [{"start": (now_utc - length * (ago + 1)).isoformat(), "end": (now_utc - length * ago).isoformat(),
               "total": sum(1 for j in created if j is None or j >= ago), "new": sum(1 for j in created if j == ago),
               "active": len(active[ago])}
              for ago in range(count - 1, -1, -1)]  # oldest first
    return {"days": days, "total": len(created), "new": sum(1 for j in created if j == 0),
            "active": len(active[0]), "series": series}


def email_exists(text: str) -> bool:
    """True when some account's email contains `text`, ignoring case."""
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    if not text:
        return False
    return next(iter(container.query_items(
        query="SELECT TOP 1 c.id FROM c WHERE IS_DEFINED(c.provider) AND CONTAINS(c.email, @email, true)",
        parameters=[{"name": "@email", "value": text}],
        enable_cross_partition_query=True,
    )), None) is not None


def get_profile(identity: dict) -> dict:
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    uid = identity.get("userId") or user_id(identity)
    return container.read_item(item=uid, partition_key=uid)
