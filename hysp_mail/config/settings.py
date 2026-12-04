"""Application settings (env-driven)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from hysp_mail.config.limits import DEFAULT_ATTACHMENT_TEXT_MAX_CHARS
from hysp_mail.protocol.addressing import canonicalize_domain


def database_url_with_driver(url: str) -> str:
    """Select the installed psycopg2 driver for a bare Postgres URL.

    SQLAlchemy 2.1 reads ``postgresql://`` as the psycopg 3 driver. This
    service installs psycopg2, so an unspecified driver is pinned here.
    """
    if url.startswith("postgresql://"):
        return "postgresql+psycopg2://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+psycopg2://" + url[len("postgres://") :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = "postgresql://postgres:postgres@localhost:5434/hysp_mail"

    JWT_SECRET: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    CORS_ORIGINS: str = "http://localhost:3001,http://127.0.0.1:3001"

    RESEND_API_KEY: str = ""
    # If empty, outbound mail uses the logged-in user's email (and optional display name).
    # Resend must allow that sender (domain or address verified in Resend).
    MAIL_FROM: str = ""

    # Object storage backend: r2 (default) or azure_blob.
    MAIL_STORAGE_BACKEND: str = "r2"
    R2_ENDPOINT_URL: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_INBOUND_BUCKET: str = ""
    # When false, skip writing outbound .eml blobs after Resend send (send still succeeds).
    OUTBOUND_STORAGE_ENABLED: bool = True
    AZURE_STORAGE_CONNECTION_STRING: str = ""
    AZURE_BLOB_CONTAINER: str = ""

    # Message queue backend: gcp_pubsub (default) or azure_servicebus.
    HYSP_MAIL_MQ_BACKEND: str = "gcp_pubsub"
    HYSP_MAIL_PUBSUB_PROJECT: str = ""
    HYSP_MAIL_PUBSUB_SUBSCRIPTION: str = ""
    HYSP_MAIL_PUBSUB_MESSAGE_TYPE: str = "bizs_inbound_mail"

    HYSP_MAIL_RULE_EVAL_TOPIC: str = ""
    HYSP_MAIL_RULE_EVAL_SUBSCRIPTION: str = ""
    HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE: str = "hysp_mail_rule_eval"
    AZURE_SERVICEBUS_CONNECTION_STRING: str = ""
    AZURE_SB_INBOUND_TOPIC: str = ""
    AZURE_SB_INBOUND_SUBSCRIPTION: str = ""
    AZURE_SB_RULE_EVAL_TOPIC: str = ""
    AZURE_SB_RULE_EVAL_SUBSCRIPTION: str = ""

    RULES_ATTACHMENT_MAX_BYTES: int = 10_485_760
    RULES_ATTACHMENT_TEXT_MAX_CHARS: int = DEFAULT_ATTACHMENT_TEXT_MAX_CHARS
    RULES_TOOL_MAX_READS: int = 20
    RULES_TOOL_MAX_ROUNDS: int = 20
    RULES_MATCH_TIMEOUT_S: int = 300
    RULES_MATCH_MAX_OUTPUT_TOKENS: int = 32_768
    RULES_OCR_TIMEOUT_S: int = 600
    RULES_IMAGE_CLASSIFY_TIMEOUT_S: int = 60
    RULES_VISION_TIMEOUT_S: int = 120
    RULES_MAX_PER_USER: int = 20
    RULES_MAX_PER_GROUP: int = 20
    RULES_LLM_MODEL: str = "gpt-5.6-terra"
    RULES_OCR_MODEL: str = "mistral-ocr-4-0"
    RULES_VISION_MODEL: str = "gpt-5.6-terra"
    RULES_IMAGE_CLASSIFY_MODEL: str = "gpt-5.6-luna"

    # Primary domain (MAIL_GROUP_DOMAIN) plus MAIL_EXTRA_DOMAINS — same capabilities for users, aliases, groups.
    MAIL_GROUP_DOMAIN: str = "bizs.dev"
    # CSV of additional inbound/outbound domains, e.g. "hysp.org,moe-team.com"
    MAIL_EXTRA_DOMAINS: str = ""

    # Static API key for machine-to-machine admin calls.
    # If empty, only JWT-authenticated admin users can access admin-only endpoints.
    ADMIN_API_KEY: str = ""
    # Server-to-server key for bizs-app mailbox provisioning (falls back to ADMIN_API_KEY).
    EXT_PROVISION_API_KEY: str = ""
    RESEND_WEBHOOK_SECRET: str | None = None

    ENVIRONMENT: str = "development"
    # Customer domain for managed mailboxes. Production stays bizs.app; a dev deployment may set bizs.dev.
    MANAGED_MAIL_DOMAIN: str = "bizs.app"
    # Comma-separated recipient allowlist. Empty disables managed send. "*" allows one recipient.
    MANAGED_MAIL_RECIPIENT_ALLOWLIST: str = ""
    # Independent HMAC secret for receipt-time epoch claims; empty disables managed ingress.
    MANAGED_MAIL_RECEIPT_SIGNING_KEY: str = ""
    # JSON array of prior signing keys. Retain until all receipts signed by them
    # are indexed or purged, including unresolved write intents.
    MANAGED_MAIL_RECEIPT_VERIFICATION_KEYS: str = ""

    # Stage 2 internal content is disabled until independent Marketplace assertion
    # and cursor signing keys are provisioned. Neither key may be a bms_ credential.
    MANAGED_CONTENT_ASSERTION_HMAC_KEY: str = ""
    MANAGED_CONTENT_CURSOR_HMAC_KEY: str = ""
    MANAGED_CONTENT_ASSERTION_ISSUER: str = "bizs-agent-marketplace"
    MANAGED_CONTENT_ASSERTION_AUDIENCE: str = "hysp-mail:managed-content"

    # Mail -> Marketplace outbox delivery only. No legacy/admin/content-key fallback.
    MANAGED_MAIL_EVENT_HMAC_KEY: str = ""
    MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN: str = ""

    # Separate managed-webmail credentials; never fall back to the legacy user JWT secret.
    # Enabling SSO also requires a strong signing key, an HTTPS audience origin, and
    # explicitly allowlisted relative return paths. Cookies are always Secure.
    MANAGED_SSO_ENABLED: bool = False
    MANAGED_SSO_SIGNING_KEY: str = ""
    # Independently held by Marketplace; Mail uses it to verify beneficiary-authorized redemption.
    MANAGED_SSO_REDEMPTION_HMAC_KEY: str = ""
    MANAGED_SSO_AUDIENCE: str = ""
    MANAGED_SSO_RETURN_PATHS: str = ""

    # Processor-only: lightweight /health for K8s liveness (matches helm service.port default).
    PROCESSOR_HEALTH_PORT: int = 8000

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _normalize_database_url(cls, v: object) -> object:
        if isinstance(v, str):
            return database_url_with_driver(v.strip())
        return v

    @field_validator("MAIL_GROUP_DOMAIN", "MANAGED_MAIL_DOMAIN", mode="before")
    @classmethod
    def _canonicalize_primary_domain(cls, v: object) -> object:
        if isinstance(v, str):
            return canonicalize_domain(v)
        return v

    @field_validator("MAIL_EXTRA_DOMAINS", mode="before")
    @classmethod
    def _canonicalize_extra_domains(cls, v: object) -> object:
        if isinstance(v, str):
            return ",".join(canonicalize_domain(domain) for domain in v.split(",") if domain.strip())
        return v

    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    def primary_domain(self) -> str:
        return self.MAIL_GROUP_DOMAIN

    def extra_domains_set(self) -> set[str]:
        return {domain for domain in self.MAIL_EXTRA_DOMAINS.split(",") if domain}

    def all_supported_domains(self) -> set[str]:
        return {self.primary_domain()} | self.extra_domains_set()


@lru_cache
def get_settings() -> Settings:
    return Settings()
