# Read the signed-in user from Cosmos DB

The current login flow authenticates with Microsoft Entra External ID and stores a small identity object in the signed session:

```python
request.session["user"] = {
    "provider": provider,
    "id": claims.get("oid") or claims.get("sub"),
    "tenant": tid,
    "name": claims.get("name"),
    "email": claims.get("email") or claims.get("preferred_username"),
}
```

Cosmos DB should hold the application profile, credits, refund requests and preferences. The browser must never read Cosmos directly.

## 1. Create the Cosmos container

Create a database such as `essay-doctor` and a container such as `users`.

Use:

```text
Partition key: /userId
```

Use the stable Entra identity as the document ID. To avoid collisions between providers or tenants, build the application ID from provider, tenant and claim ID:

```python
def app_user_id(provider: str, tenant: str, subject: str) -> str:
    return f"{provider}:{tenant}:{subject}"
```

A user document can look like this:

```json
{
  "id": "external:89c24628-66c8-4ba4-b7ec-dff4f3fb1bc4:USER_ID",
  "userId": "external:89c24628-66c8-4ba4-b7ec-dff4f3fb1bc4:USER_ID",
  "provider": "external",
  "tenant": "89c24628-66c8-4ba4-b7ec-dff4f3fb1bc4",
  "subject": "USER_ID",
  "email": "person@example.com",
  "name": "Person Name",
  "creditBalance": 1000,
  "createdAt": "2026-01-01T00:00:00Z",
  "lastLoginAt": "2026-01-01T00:00:00Z"
}
```

Do not use email as the document ID. Email addresses can change and are not the identity key.

## 2. Add server settings

Add these fields to `app_server/app/config.py`:

```python
cosmos_endpoint: str = ""
cosmos_key: str = ""
cosmos_database: str = "essay-doctor"
cosmos_users_container: str = "users"
```

Local `.env`:

```text
COSMOS_ENDPOINT=https://your-account.documents.azure.com:443/
COSMOS_KEY=your-secret-key
COSMOS_DATABASE=essay-doctor
COSMOS_USERS_CONTAINER=users
```

Do not put these values in HTML or JavaScript. In Azure, prefer a managed identity and `DefaultAzureCredential` over a stored Cosmos key.

Install the SDK in the server environment:

```powershell
python -m pip install azure-cosmos
```

## 3. Create a small Cosmos repository

Create `app_server/app/users.py`:

```python
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache

from azure.cosmos import CosmosClient, exceptions

from .config import Settings, get_settings


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def app_user_id(user: dict) -> str:
    return f"{user['provider']}:{user.get('tenant') or 'unknown'}:{user['id']}"


@lru_cache
def container():
    s = get_settings()
    if not s.cosmos_endpoint or not s.cosmos_key:
        return None
    client = CosmosClient(s.cosmos_endpoint, credential=s.cosmos_key)
    database = client.get_database_client(s.cosmos_database)
    return database.get_container_client(s.cosmos_users_container)


def ensure_user(identity: dict) -> dict:
    c = container()
    if c is None:
        return identity

    uid = app_user_id(identity)
    timestamp = now()
    try:
        existing = c.read_item(item=uid, partition_key=uid)
    except exceptions.CosmosResourceNotFoundError:
        existing = {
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
        c.create_item(existing)
        return existing

    # Refresh identity fields without touching credits or ledger-related fields.
    patch = [
        {"op": "set", "path": "/email", "value": identity.get("email")},
        {"op": "set", "path": "/name", "value": identity.get("name")},
        {"op": "set", "path": "/lastLoginAt", "value": timestamp},
    ]
    return c.patch_item(item=uid, partition_key=uid, patch_operations=patch)
```

If the container is not configured locally, this example returns the session identity so local login still works. In production, fail closed or log a configuration error if user persistence is required.

## 4. Call it after OAuth succeeds

In `app_server/app/main.py`, import the repository:

```python
from . import auth, billing, jobs, users
```

In the callback, build the identity first, then persist it before redirecting:

```python
identity = {
    "provider": provider,
    "id": claims.get("oid") or claims.get("sub"),
    "tenant": tid,
    "name": claims.get("name"),
    "email": claims.get("email") or claims.get("preferred_username"),
}

profile = users.ensure_user(identity)
request.session.clear()
request.session["user"] = {
    "provider": profile.get("provider"),
    "id": profile.get("subject") or identity["id"],
    "tenant": profile.get("tenant"),
    "name": profile.get("name"),
    "email": profile.get("email"),
    "userId": profile.get("userId"),
}
return RedirectResponse(saved["next"])
```

For credit and job ownership, use `request.session["user"]["userId"]`, not the email address.

## 5. Read the profile in API routes

Use a dependency that loads the profile from Cosmos:

```python
def db_user(request: Request) -> dict:
    identity = api_user(request)
    uid = identity.get("userId") or users.app_user_id(identity)
    return users.get_user(uid)
```

Then `/api/me` can return a safe, limited response:

```python
@app.get("/api/me")
def me(user: dict = Depends(db_user)):
    return JSONResponse({
        "id": user["userId"],
        "name": user.get("name"),
        "email": user.get("email"),
        "creditBalance": user.get("creditBalance", 0),
    }, headers={"Cache-Control": "no-store"})
```

Do not return Cosmos keys, internal ledger fields or private storage URLs.

## Important credit rule

Login must never reset `creditBalance` to 1,000. Set the initial balance only when creating the user document. Later logins should update only profile fields and `lastLoginAt`. Credit purchases, spending and Earn Credit refunds must use a ledger and Cosmos transactional batches.
