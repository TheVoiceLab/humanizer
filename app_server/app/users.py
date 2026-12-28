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


def get_profile(identity: dict) -> dict:
    container = _container()
    if container is None:
        raise RuntimeError("Cosmos DB is not configured")
    uid = identity.get("userId") or user_id(identity)
    return container.read_item(item=uid, partition_key=uid)
