"""Environment configuration. Production refuses to start with missing or weak secrets."""

from __future__ import annotations

import base64
import binascii
import os
import re
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Docker and Kubernetes can mount secrets as files, named like the variables in lower case
# (signet_master_key). An environment variable wins over a file.
SECRETS = Path("/run/secrets")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SIGNET_", env_file=None, extra="ignore",
                                      validate_default=True,
                                      secrets_dir=SECRETS if SECRETS.is_dir() else None)  # fmt: skip

    environment: Literal["development", "test", "production"] = "production"
    database_url: str = "postgresql+psycopg://signet_app@localhost/signet"
    db_pool_size: int = 10
    base_url: str = Field("", description="Falls back to RENDER_EXTERNAL_URL, which Render sets")
    static_dir: str | None = None
    log_level: str = "INFO"
    metrics_token: str = Field("", description="Turns on /metrics for callers with this token")
    trusted_proxies: int = Field(0, description="How many reverse proxies set X-Forwarded-For")
    client_ip_header: str = Field(
        "", description="Header in which the outermost proxy names the client. It must overwrite it"
    )
    record_ip: bool = True

    # Secrets. 32 random bytes, base64. Generate with: python -m app.cli gen-key
    master_key: str = ""
    previous_master_keys: str = Field("", description="Comma separated, for key rotation")
    audit_key: str = ""
    jwt_secret: str = ""

    access_minutes: int = 10
    session_idle_minutes: int = 60
    session_hours: int = 12
    login_max_failures: int = 5
    login_lock_minutes: int = 15
    login_rate_per_minute: int = Field(60, description="Sign-in attempts per client address")
    rate_limit_per_minute: int = 600

    storage_backend: Literal["local", "s3", "azure"] = "local"
    storage_path: str = "./var/objects"
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint: str = ""
    s3_kms_key: str = ""
    azure_account_url: str = ""
    azure_container: str = "signet"
    azure_authority_host: str = "login.microsoftonline.com"

    max_upload_mb: int = 100
    scratch_dir: str | None = None
    pdf_timeout_seconds: int = 90
    pdf_memory_mb: int = 1536
    pdf_parallel: int = Field(
        2, ge=1, description="PDF processes at a time, per web or worker process"
    )

    worker_threads: int = Field(4, ge=1, le=32, description="Background jobs at a time, per worker")

    clamav_host: str = ""
    clamav_port: int = 3310

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = "signet@localhost"
    mail_dir: str = Field("", description="Development only: write emails to this folder")

    seal_p12_path: str = ""
    seal_p12_password: str = ""
    seal_keyvault_url: str = ""
    seal_keyvault_key: str = ""
    seal_cert_path: str = Field("", description="PEM chain for the Key Vault seal, leaf first")
    tsa_url: str = ""
    revocation_mode: Literal["off", "soft", "hard"] = "soft"
    outbound_allowlist: str = Field(
        "", description="Comma separated hosts. When set, all other outbound HTTP is refused"
    )
    allow_private_webhooks: bool = False
    internal_pki_hosts: str = Field(
        "", description="Comma separated OCSP and CRL hosts that may have private addresses"
    )
    ca_file: str = Field("", description="PEM file with internal authorities to trust as well")

    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_required_amr: str = Field("", description="For example mfa")
    oidc_groups_claim: str = "groups"
    oidc_auto_provision: bool = True
    local_login: bool = True

    @field_validator("database_url")
    @classmethod
    def _driver(cls, value: str) -> str:
        """Hosting services hand out postgres:// addresses without the driver's name."""
        return re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", value)

    @field_validator("base_url")
    @classmethod
    def _address(cls, value: str) -> str:
        value = value.strip() or os.environ.get("RENDER_EXTERNAL_URL", "")
        return (value or "http://localhost:8000").rstrip("/")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def secure_cookies(self) -> bool:
        return self.is_production or self.base_url.startswith("https://")

    @model_validator(mode="after")
    def _check(self) -> Settings:
        for name in ("master_key", "audit_key"):
            decode_key(getattr(self, name), f"SIGNET_{name.upper()}")
        if len(self.jwt_secret) < 32:
            raise ValueError("SIGNET_JWT_SECRET must be at least 32 characters")
        if len({self.master_key, self.audit_key, self.jwt_secret}) != 3:
            raise ValueError(
                "SIGNET_MASTER_KEY, SIGNET_AUDIT_KEY and SIGNET_JWT_SECRET must differ"
            )
        if self.metrics_token and len(self.metrics_token) < 24:
            raise ValueError("SIGNET_METRICS_TOKEN must be at least 24 characters")
        if self.is_production:
            if self.mail_dir:
                raise ValueError("SIGNET_MAIL_DIR is for development only")
            if not self.base_url.startswith("https://"):
                raise ValueError("SIGNET_BASE_URL must use https:// in production")
            if self.smtp_host and self.smtp_security == "none" and self.smtp_password:
                raise ValueError("SMTP credentials need SIGNET_SMTP_SECURITY=starttls or tls")
        return self


def decode_key(value: str, name: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{name} must be base64") from exc
    if len(raw) != 32:
        raise ValueError(f"{name} must be 32 random bytes, base64 encoded")
    return raw


settings = Settings()
