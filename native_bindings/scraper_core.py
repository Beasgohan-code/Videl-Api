"""
Videl-Api C Scraper Core — Python bindings via ctypes.
Calls the compiled scraper_core.so shared library for high-performance
URL parsing, format selection, and download progress calculation.
Falls back to pure Python if the shared library is unavailable.
"""

import ctypes
import os
import logging
from typing import Optional, Tuple, List, Dict, Any

logger = logging.getLogger("videl.scraper_core")

_LIB_PATH = os.path.join(os.path.dirname(__file__), "..", "c_scraper_core", "scraper_core.so")
_LIB = None

try:
    _LIB = ctypes.CDLL(os.path.abspath(_LIB_PATH))
    # vd_detect_source
    _LIB.vd_detect_source.argtypes = [ctypes.c_char_p]
    _LIB.vd_detect_source.restype = ctypes.c_int
    # vd_get_source_name
    _LIB.vd_get_source_name.argtypes = [ctypes.c_int]
    _LIB.vd_get_source_name.restype = ctypes.c_char_p
    # vd_is_playlist
    _LIB.vd_is_playlist.argtypes = [ctypes.c_char_p]
    _LIB.vd_is_playlist.restype = ctypes.c_int
    # vd_select_best_format
    _LIB.vd_select_best_format.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),  # format_info_t array (opaque)
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
    ]
    _LIB.vd_select_best_format.restype = ctypes.c_int
    # vd_calc_progress
    _LIB.vd_calc_progress.argtypes = [ctypes.c_double, ctypes.c_double]
    _LIB.vd_calc_progress.restype = ctypes.c_double
    # vd_calc_speed
    _LIB.vd_calc_speed.argtypes = [ctypes.c_double, ctypes.c_double]
    _LIB.vd_calc_speed.restype = ctypes.c_double
    # vd_format_bytes
    _LIB.vd_format_bytes.argtypes = [ctypes.c_longlong, ctypes.c_char_p, ctypes.c_size_t]
    _LIB.vd_format_bytes.restype = ctypes.c_int
    # vd_extract_youtube_id
    _LIB.vd_extract_youtube_id.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
    _LIB.vd_extract_youtube_id.restype = ctypes.c_int
    # vd_version
    _LIB.vd_version.argtypes = []
    _LIB.vd_version.restype = ctypes.c_char_p
    logger.info("C scraper core loaded from %s", _LIB_PATH)
except OSError as exc:
    logger.warning("C scraper core not available (%s); using pure Python fallback", exc)
    _LIB = None


def detect_source(url: str) -> Tuple[int, str]:
    """Detect source from URL. Returns (index, name)."""
    if _LIB:
        idx = _LIB.vd_detect_source(url.encode("utf-8"))
        name = _LIB.vd_get_source_name(idx).decode("utf-8")
        return idx, name
    # Pure Python fallback
    domains = [
        ("youtube.com", "YouTube", 100), ("youtu.be", "YouTube", 100),
        ("music.youtube.com", "YouTube Music", 95), ("soundcloud.com", "SoundCloud", 90),
        ("open.spotify.com", "Spotify", 85), ("spotify.com", "Spotify", 85),
        ("music.apple.com", "Apple Music", 80), ("deezer.com", "Deezer", 75),
        ("bandcamp.com", "Bandcamp", 70), ("tiktok.com", "TikTok", 65),
        ("vt.tiktok.com", "TikTok", 65), ("instagram.com", "Instagram", 60),
        ("facebook.com", "Facebook", 55), ("fb.watch", "Facebook", 55),
        ("twitter.com", "X / Twitter", 50), ("x.com", "X / Twitter", 50),
        ("vimeo.com", "Vimeo", 45), ("dailymotion.com", "Dailymotion", 40),
        ("audius.co", "Audius", 35), ("audius.fm", "Audius", 35),
        ("jiosaavn.com", "JioSaavn", 30),
    ]
    best_idx = -1
    best_score = 0
    for i, (domain, name, score) in enumerate(domains):
        if domain.lower() in url.lower():
            if score > best_score:
                best_score = score
                best_idx = i
    name = domains[best_idx][1] if best_idx >= 0 else "Unknown"
    return best_idx, name


def is_playlist(url: str) -> bool:
    """Check if URL is a playlist."""
    if _LIB:
        return bool(_LIB.vd_is_playlist(url.encode("utf-8")))
    return ("playlist" in url.lower()) or ("list=" in url.lower())


def calc_progress(downloaded: float, total: float) -> float:
    """Calculate download progress percentage."""
    if _LIB:
        return float(_LIB.vd_calc_progress(ctypes.c_double(downloaded), ctypes.c_double(total)))
    if total <= 0:
        return 0.0
    p = (downloaded / total) * 100.0
    return max(0.0, min(100.0, p))


def calc_speed(bytes_downloaded: float, elapsed_seconds: float) -> float:
    """Calculate download speed in bytes per second."""
    if _LIB:
        return float(_LIB.vd_calc_speed(ctypes.c_double(bytes_downloaded), ctypes.c_double(elapsed_seconds)))
    if elapsed_seconds <= 0:
        return 0.0
    return bytes_downloaded / elapsed_seconds


def format_bytes(bytes_val: int) -> str:
    """Format bytes to human-readable string."""
    if _LIB:
        buf = ctypes.create_string_buffer(64)
        _LIB.vd_format_bytes(ctypes.c_longlong(bytes_val), buf, ctypes.c_size_t(64))
        return buf.value.decode("utf-8")
    sizes = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    dbl = float(bytes_val)
    while dbl >= 1024.0 and i < 4:
        dbl /= 1024.0
        i += 1
    return f"{dbl:.2f} {sizes[i]}"


def extract_youtube_id(url: str) -> Optional[str]:
    """Extract video ID from YouTube URL."""
    if _LIB:
        buf = ctypes.create_string_buffer(64)
        ret = _LIB.vd_extract_youtube_id(
            url.encode("utf-8"), buf, ctypes.c_size_t(64)
        )
        if ret >= 0:
            return buf.value.decode("utf-8")
        return None
    # Pure Python fallback
    for pat in ("youtu.be/", "v=", "watch?v="):
        p = url.find(pat)
        if p >= 0:
            p += len(pat)
            end = len(url)
            for ch in ("&", "?", "#", "/"):
                idx = url.find(ch, p)
                if idx >= 0 and idx < end:
                    end = idx
            vid = url[p:end]
            return vid if vid else None
    return None


def version() -> str:
    """Return scraper core version."""
    if _LIB:
        return _LIB.vd_version().decode("utf-8")
    return "3.2.0-py"
