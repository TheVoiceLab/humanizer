# Credits with Cosmos DB and Stripe

The workspace now has the credit UI:

- `app.html` shows the current balance and a **Purchase more** button.
- The dialog offers 500, 1,200 and 3,000 credits.
- `app.js` reads `GET /api/credits` and sends `POST /api/credits/checkout` with `{ "credits": 500 }`, `{ "credits": 1200 }` or `{ "credits": 3000 }`.
- The API must return `{ "url": "https://checkout.stripe.com/..." }`.
- The UI does not add credits after returning from Checkout. Only a verified Stripe webhook may do that.

The purchase dialog explains that Essay.Doctor is free and does not add a service fee. The payment platform applies the processing adjustment to credit purchases: $0.30 plus 3% of the payment. Credit purchases cannot be refunded, so the UI offers a $1 starter package.

The displayed formula is:

```text
credits added = (payment - $0.30) × 97%
```

The current UI examples use whole-credit rounding: $1 → 68 credits, $5 → 456 credits, and $10 → 941 credits. Treat these as UI examples only. The server must calculate the final balance from its own validated package table and never trust the browser's credit count.

## Recommended data model

Use one Cosmos DB container, for example `accounts`, with partition key `/userId`:

```json
{
  "id": "user-id-from-the-session",
  "userId": "user-id-from-the-session",
  "email": "person@example.com",
  "creditBalance": 1000,
  "createdAt": "2026-01-01T00:00:00Z",
  "updatedAt": "2026-01-01T00:00:00Z"
}
```

Use a second container, for example `creditLedger`, with partition key `/userId`:

```json
{
  "id": "stripe-event-or-operation-id",
  "userId": "user-id-from-the-session",
  "type": "purchase",
  "credits": 1200,
  "stripeSessionId": "cs_test_...",
  "stripePaymentIntentId": "pi_...",
  "createdAt": "2026-01-01T00:00:00Z"
}
```

The ledger is important. It makes webhook handling idempotent. Stripe can deliver the same event more than once, so the webhook must first check whether the event or Checkout Session already exists in `creditLedger`.

## Stripe products

Create one-time prices in Stripe Test mode first:

| Package | Credits | Price |
|---|---:|---:|
| Starter | 500 | $5 |
| Popular | 1,200 | $10 |
| Large | 3,000 | $20 |

Keep the mapping on the server, not in the browser:

```python
CREDIT_PACKAGES = {
    500: "price_...",
    1200: "price_...",
    3000: "price_...",
}
```

The browser may send `credits: 1200`, but the server must validate that value and select the corresponding Stripe Price ID itself. Never accept a price ID or dollar amount from the browser.

## Endpoint flow

### `GET /api/credits`

1. Require the signed-in user with the existing session dependency.
2. Read the account document by `userId` and its partition key.
3. If it does not exist, create it with the initial balance, for example 1,000 credits.
4. Return only the balance:

```json
{ "balance": 1000 }
```

### `POST /api/credits/checkout`

1. Require the signed-in user.
2. Require JSON and validate `credits` against `CREDIT_PACKAGES`.
3. Create a Stripe Checkout Session with `mode="payment"` and the server-selected one-time price.
4. Set `client_reference_id` to the authenticated user's stable ID.
5. Put `user_id` and `credits` in Checkout Session metadata.
6. Use local return URLs during local development and the production URL in production.
7. Return the Checkout URL.

Example shape:

```python
session = stripe.checkout.Session.create(
    mode="payment",
    line_items=[{"price": CREDIT_PACKAGES[credits], "quantity": 1}],
    customer_email=user["email"],
    client_reference_id=user["id"],
    metadata={"user_id": user["id"], "credits": str(credits)},
    success_url=f"{settings.base_url}/app.html?credits=success",
    cancel_url=f"{settings.base_url}/app.html?credits=cancelled",
    api_key=settings.stripe_secret_key,
)
```

### `POST /api/stripe/webhook`

1. Read the raw request body. Do not parse and re-serialize it before verification.
2. Verify the `Stripe-Signature` header with `STRIPE_WEBHOOK_SECRET`.
3. Handle `checkout.session.completed` only after payment is complete.
4. Read `user_id` and `credits` from Stripe metadata, or resolve the session's `client_reference_id`.
5. Check the ledger for the Checkout Session ID. If it already exists, return 200 without adding credits again.
6. Add the ledger record and increment the account balance atomically.

For Cosmos DB, use a transactional batch because both documents share the same `userId` partition key:

```python
batch = container.create_transactional_batch(partition_key=user_id)
batch.create_item(ledger_doc)
batch.replace_item(account["id"], {**account, "creditBalance": account["creditBalance"] + credits})
batch.execute()
```

If the ledger item already exists, treat the event as already processed. If the batch fails because the account changed, reread the account and retry with the current ETag or use an optimistic-concurrency loop.

## Earn Credit workflow

The Evaluator panel now includes an **Earn Credit** service. A user can upload a screenshot of the result's performance from a major AI detector and submit it to:

```text
POST /api/credits/refund-request
Content-Type: multipart/form-data
field: screenshot=<image>
```

The backend still needs to be added. It should:

1. Require the signed-in user.
2. Validate image type and size, for example PNG/JPEG/WebP and a 5 MB limit.
3. Store the file in private Azure Blob Storage or another private object store, not directly in a public Cosmos document.
4. Create a Cosmos `creditRefundRequests` document with the user ID, screenshot blob path, related tool/job ID, status `pending`, and timestamps.
5. Review the detector evidence.
6. If the request qualifies, add a positive ledger entry for the refunded credit and update the account balance in the same Cosmos transactional batch.
7. Mark the request `approved` or `rejected` and prevent duplicate refunds with an idempotency key.

The UI says the service is free and that qualifying requests receive the used credit back after review. Do not automatically refund from the browser or trust a screenshot alone to change the balance.


Do not let the browser decrement credits. Each tool endpoint should:

1. Identify the user from the session.
2. Calculate the server-side cost.
3. Atomically decrement the account balance only if the balance is sufficient.
4. Write a negative ledger entry, such as `type: "stylizer"` and `credits: -10`.
5. Run the tool after the reservation succeeds, or use a reservation/refund state if processing can fail.

A simple production-safe ledger should also include `status: reserved|committed|refunded` and an operation ID for each tool request.

## Environment variables

Add these to `app_server/.env` locally and to the deployment environment. Never commit the values:

```text
COSMOS_ENDPOINT=https://<account>.documents.azure.com:443/
COSMOS_KEY=<secret>
COSMOS_DATABASE=essay-doctor
COSMOS_ACCOUNTS_CONTAINER=accounts
COSMOS_LEDGER_CONTAINER=creditLedger
STRIPE_WEBHOOK_SECRET=whsec_...
```

The existing `STRIPE_SECRET_KEY` remains server-only. Use Stripe Test mode while developing.

## Local Stripe testing

Run the app locally, then forward Stripe events to the local webhook with the Stripe CLI:

```powershell
stripe listen --forward-to localhost:8000/api/stripe/webhook
```

Copy the displayed `whsec_...` into `STRIPE_WEBHOOK_SECRET`. Complete a Test Checkout, then verify that the webhook adds credits once. Repeat the same event delivery to confirm the balance does not increase twice.
