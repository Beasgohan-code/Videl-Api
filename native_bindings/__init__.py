"""Videl-Api native bindings (Rust API key core + C scraper core)."""

from .api_key_core import (
    KEY_PREFIX, TOKEN_PREFIX_VYT, TOKEN_PREFIX_VOWN,
    make_key, make_token, hash_key, verify_key_hash,
    build_key_record, check_quota, consume_quota,
)
from .scraper_core import (
    detect_source, is_playlist, calc_progress, calc_speed,
    format_bytes, extract_youtube_id, version,
)

__all__ = [
    "KEY_PREFIX", "TOKEN_PREFIX_VYT", "TOKEN_PREFIX_VOWN",
    "make_key", "make_token", "hash_key", "verify_key_hash",
    "build_key_record", "check_quota", "consume_quota",
    "detect_source", "is_playlist", "calc_progress", "calc_speed",
    "format_bytes", "extract_youtube_id", "version",
]
