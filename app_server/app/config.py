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

    app_name: str = "Essay.Doctor"
    base_url: str = "http://localhost:8000"
    session_secret: str
    cookie_secure: bool = False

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
    # Testing only: when nobody is signed in, the membership API acts as this customer.
    # Ignored unless the Stripe key is a test key (sk_test_/rk_test_). Leave empty in production.
    mock_customer_email: str = ""

    @property
    def allowed_tenants(self) -> set[str]:
        return {t.lower() for t in _split(self.entra_allowed_tenants)}


@lru_cache
def get_settings() -> Settings:
    return Settings()
