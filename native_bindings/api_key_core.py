"""
Videl-Api API Key Core — Pure Python fallback.
Used when the Rust PyO3 module (videl_api_key_core) is not available.
Provides the same interface as the Rust module.
"""

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Sequence

KEY_PREFIX = "videl_"
TOKEN_PREFIX_VYT = "vyt_"
TOKEN_PREFIX_VOWN = "vown_"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _now_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def make_key() -> str:
    """Generate a new API key with prefix."""
    return KEY_PREFIX + secrets.token_urlsafe(40)


def make_token(prefix: str) -> str:
    """Generate a bearer token with the given prefix."""
    return prefix + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    """Hash an API key using SHA-256."""
    return hashlib.sha256(key.encode()).hexdigest()


def verify_key_hash(raw_key: str, stored_hash: str) -> bool:
    """Verify a raw key against a stored SHA-256 hash (constant-time compare)."""
    computed = hash_key(raw_key)
    if len(computed) != len(stored_hash):
        return False
    diff = 0
    for a, b in zip(computed.encode(), stored_hash.encode()):
        diff |= a ^ b
    return diff == 0


def build_key_record(
    key_id: str,
    raw_key: str,
    owner_id: int,
    scopes: Sequence[str],
    expires_at: Optional[str] = None,
    rate_limit: Optional[int] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a key record dictionary for storage."""
    record: Dict[str, Any] = {
        "_id": key_id,
        "key_prefix": raw_key[:8],
        "key_hash": hash_key(raw_key),
        "owner_id": owner_id,
        "scopes": list(scopes),
        "active": True,
        "created_at": _now_iso(),
        "expires_at": expires_at,
        "rate_limit": rate_limit,
        "last_used_at": None,
        "usage_count": 0,
        "daily_requests": 0,
        "daily_requests_date": _now_date(),
        "monthly_requests": 0,
        "monthly_requests_month": _now_month(),
        "daily_bytes": 0,
        "daily_bytes_date": _now_date(),
        "monthly_bytes": 0,
        "monthly_bytes_month": _now_month(),
    }
    if label is not None:
        record["label"] = label
    return record


def check_quota(
    record: Dict[str, Any],
    requested_bytes: int = 0,
    daily_req_limit: Optional[int] = None,
    monthly_req_limit: Optional[int] = None,
    daily_byte_limit: Optional[int] = None,
    monthly_byte_limit: Optional[int] = None,
) -> Optional[str]:
    """Check quota limits for a key record. Returns error message or None."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    month = now.strftime("%Y-%m")

    daily_requests = record.get("daily_requests", 0)
    daily_requests_date = record.get("daily_requests_date", "")
    daily_bytes = record.get("daily_bytes", 0)
    daily_bytes_date = record.get("daily_bytes_date", "")
    monthly_requests = record.get("monthly_requests", 0)
    monthly_requests_month = record.get("monthly_requests_month", "")
    monthly_bytes = record.get("monthly_bytes", 0)
    monthly_bytes_month = record.get("monthly_bytes_month", "")

    if daily_requests_date != today:
        daily_requests = 0
        daily_requests_date = today
        daily_bytes = 0
        daily_bytes_date = today
    if monthly_requests_month != month:
        monthly_requests = 0
        monthly_requests_month = month
        monthly_bytes = 0
        monthly_bytes_month = month

    if daily_req_limit is not None and daily_requests >= daily_req_limit:
        return "Daily request quota exceeded"
    if monthly_req_limit is not None and monthly_requests >= monthly_req_limit:
        return "Monthly request quota exceeded"
    if daily_byte_limit is not None and daily_bytes + requested_bytes > daily_byte_limit:
        return "Daily byte quota exceeded"
    if monthly_byte_limit is not None and monthly_bytes + requested_bytes > monthly_byte_limit:
        return "Monthly byte quota exceeded"

    return None


def consume_quota(record: Dict[str, Any], response_bytes: int = 0) -> Dict[str, Any]:
    """Consume quota from a record (returns updated counts)."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    month = now.strftime("%Y-%m")

    updated = dict(record)

    daily_requests = record.get("daily_requests", 0)
    daily_requests_date = record.get("daily_requests_date", "")
    daily_bytes = record.get("daily_bytes", 0)
    daily_bytes_date = record.get("daily_bytes_date", "")
    monthly_requests = record.get("monthly_requests", 0)
    monthly_requests_month = record.get("monthly_requests_month", "")
    monthly_bytes = record.get("monthly_bytes", 0)
    monthly_bytes_month = record.get("monthly_bytes_month", "")

    if daily_requests_date != today:
        daily_requests = 0
        daily_requests_date = today
        daily_bytes = 0
        daily_bytes_date = today
    if monthly_requests_month != month:
        monthly_requests = 0
        monthly_requests_month = month
        monthly_bytes = 0
        monthly_bytes_month = month

    daily_requests += 1
    monthly_requests += 1
    daily_bytes += response_bytes
    monthly_bytes += response_bytes

    updated.update({
        "daily_requests": daily_requests,
        "daily_requests_date": daily_requests_date,
        "daily_bytes": daily_bytes,
        "daily_bytes_date": daily_bytes_date,
        "monthly_requests": monthly_requests,
        "monthly_requests_month": monthly_requests_month,
        "monthly_bytes": monthly_bytes,
        "monthly_bytes_month": monthly_bytes_month,
    })
    return updated
