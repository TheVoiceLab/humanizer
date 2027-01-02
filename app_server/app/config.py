from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# app_server/.env, found no matter which folder the server is started from.
# On Vercel there is no .env file; settings come from the project's environment variables.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    app_name: str = "Essay Doctor"
    base_url: str = "http://localhost:8000"
    session_secret: str
    cookie_secure: bool = False
    # How long a signed-in visitor stays signed in without visiting (days).
    session_days: int = 30

    entra_client_id: str = ""
    entra_client_secret: str = ""
    entra_authority_tenant: str = "common"
    entra_allowed_tenants: str = ""

    external_tenant_name: str = ""
    external_client_id: str = ""
    external_client_secret: str = ""

    # Membership billing. Empty = the dashboard shows the membership as a mock.
    stripe_secret_key: str = ""   # sk_test_... while testing
    stripe_price_id: str = ""     # price_... of the $1.99/month recurring price
    # In .env / app settings: STRIPE_WEBHOOK=whsec_... (the signing secret of the Stripe webhook endpoint).
    # Optional: credits are also added when the buyer returns from Checkout, but the webhook catches
    # buyers who close the tab before returning.
    stripe_webhook: str = ""
    # Testing only: when nobody is signed in, the membership API acts as this customer.
    # Ignored unless the Stripe key is a test key (sk_test_/rk_test_). Leave empty in production.
    mock_customer_email: str = ""

    # Cosmos DB user profiles and credit records.
    cosmos_endpoint: str = ""
    cosmos_key: str = ""
    cosmos_database: str = "essay-doctor"
    cosmos_users_container: str = "users"
    # ToHuman humanizer API keys (app/tohuman.py). In .env: TO_HUMAN_TOKEN=["key1","key2"], a JSON list.
    to_human_token: list[str] = []
    # Pangram AI detector API key (app/detector.py). In .env: PANGRAM_KEY=...
    pangram_key: str = ""
    # Pangram model selector. "latest" = the highest numbered model the key lists (e.g. pangram-4.2);
    # or a fixed name such as "pangram-4.1".
    pangram_model: str = "latest"
    # Foundry (draft evaluation). One deployment per diagnosis tier. Names are Foundry deployment names;
    # they are never sent to the browser. The endpoint and key come from FOUNDRY_OPENAI_ENDPOINT and FOUNDRY_API_KEY.
    foundry_openai_endpoint: str = ""
    foundry_api_key: str = ""
    foundry_resident: str = "gpt-6-luna"
    foundry_fellow: str = "DeepSeek-V4-Pro"
    foundry_attending: str = "gpt-6.2-sol"
    foundry_chief: str = "gpt-6.3-astra"

    # Azure SQL: one table per tool (Reconstructor first). SQL authentication.
    azure_sql_server: str = ""      # e.g. <server-name>.database.windows.net
    azure_sql_database: str = ""
    azure_sql_user: str = ""
    azure_sql_password: str = ""

    # Batch tools (Reconstructor, Evaluator). Requests are always accepted and queued; this flag says
    # whether the batch worker is running right now. Offline means "processed within 24 hours".
    batch_service_online: bool = False
    # When the batch engine runs each day, as HH:MM in the given time zone. Shown to users as "next batch".
    batch_run_time: str = "19:00"
    batch_timezone: str = "America/New_York"
    # Where the local request queue is kept. Empty = app_server/data. Local development only: serverless
    # hosts such as Vercel can't keep files, so production needs a database-backed store.
    job_data_dir: str = ""
    # External grammar-correction provider. The endpoint may be the provider root or a full API path.
    deceptioner_endpoint: str = ""
    deceptioner_key: str = ""

    @property
    def allowed_tenants(self) -> set[str]:
        return {t.lower() for t in _split(self.entra_allowed_tenants)}


@lru_cache
def get_settings() -> Settings:
    return Settings()
