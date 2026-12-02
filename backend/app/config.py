"""Application configuration. All secrets come from environment variables / secrets manager."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="DT_", extra="ignore")

    app_name: str = "DualTrade AI"
    environment: str = "development"  # development | staging | production
    debug: bool = False

    database_url: str = "postgresql+asyncpg://dualtrade:dualtrade@localhost:5432/dualtrade"
    redis_url: str | None = None  # optional; in-process fallback is used when absent

    # Security
    jwt_secret: str = Field(default="CHANGE-ME-dev-only-jwt-secret-please-rotate", min_length=32)
    jwt_algorithm: str = "HS256"
    session_idle_timeout_minutes: int = 30
    session_absolute_timeout_hours: int = 12
    # 32-byte base64 key for AES-256-GCM credential encryption. In production load from a
    # secrets manager (Azure Key Vault / AWS Secrets Manager / HashiCorp Vault) into this env var.
    credential_encryption_key: str = ""
    credential_key_id: str = "k1"
    cors_origins: list[str] = ["http://localhost:3000"]
    # Browser origin of this deployment, e.g. http://187.77.184.102. Added to CORS when set.
    public_origin: str = ""
    # Send HSTS only behind real HTTPS. A raw-IP test server on port 80 must leave this false.
    https_enabled: bool = False
    # True when MT5 workers run on the same machine as this API (local PC). False on a remote
    # server: 127.0.0.1 is the server itself, not the tester's PC.
    workers_on_app_host: bool = True
    # When workers run on a separate Windows MT5 host, set this to that machine's IP or hostname
    # (e.g. 203.0.113.50). The app will suggest http://<host>:9101 for new accounts—not 127.0.0.1.
    worker_public_host: str = ""
    auto_connect_simulator: bool = True
    # Create the two simulated demo accounts on startup when the users table is in Demo Mode
    # and those logins are missing. Shared test servers use this so buy/sell works immediately.
    auto_seed_demo: bool = False
    password_reset_ttl_minutes: int = 30

    # Bootstrap admin (only used when the users table is empty)
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    # Trading
    magic_number: int = 770077  # identifies application-managed positions at the broker
    default_deviation_points: int = 20
    monitor_interval_ms: int = 500
    account_sync_interval_ms: int = 1000
    stale_tick_seconds: float = 5.0
    worker_heartbeat_timeout_seconds: float = 10.0
    order_timeout_seconds: float = 8.0
    reconcile_attempts: int = 5
    reconcile_delay_seconds: float = 0.5
    duplicate_window_seconds: float = 3.0
    display_timezone: str = "Asia/Kolkata"

    # Demo simulator
    sim_latency_ms_min: int = 15
    sim_latency_ms_max: int = 60
    sim_seed: int | None = None

    # Remote MT5 workers: HMAC request signing (shared secret per worker stored in DB, encrypted)
    worker_request_tolerance_seconds: int = 30

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
