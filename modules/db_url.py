"""Database URL normalization for sync vs async SQLAlchemy engines."""
from __future__ import annotations

import os
from urllib.parse import urlparse


def assert_local_test_db(conn_or_url: str | None = None) -> None:
    """
    Enforce local test database safety check only when explicitly requested
    via the EXO_REQUIRE_LOCAL_DB=1 environment variable.
    When unset or 0, normal operation (production, staging, CI) is permitted.
    """
    require_local = os.environ.get("EXO_REQUIRE_LOCAL_DB", "").strip().lower() in ("1", "true", "yes", "on")
    if not require_local:
        return

    raw = conn_or_url or get_database_url()
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    # Strip brackets for IPv6 if present
    host = host.strip("[]")
    if host not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError(
            f"REFUSING TO RUN: Target database host '{host}' is not a local database. "
            f"Expected localhost / 127.0.0.1 / ::1 when EXO_REQUIRE_LOCAL_DB=1 is set."
        )


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def normalize_sync_database_url(url: str | None = None) -> str:
    """Return a psycopg2-compatible URL for sync SQLAlchemy engines."""
    raw = url or get_database_url()
    if raw.startswith("postgresql+asyncpg://"):
        return raw.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+psycopg2://", 1)
    return raw


def normalize_async_database_url(url: str | None = None) -> str:
    """Return an asyncpg-compatible URL for FastAPI / async SQLAlchemy."""
    raw = url or get_database_url()
    if raw.startswith("postgresql+psycopg2://"):
        return raw.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw
