"""
Videl-Api Telegram Bot — Rich Text UI Edition
aiogram 3.x Dispatcher + Router with aiogram.utils.markdown rich text.
Multi-source media download bot with full API key control.
Native acceleration: Rust (PyO3) API key crypto + C scraper core via ctypes.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    CallbackQuery,
    InlineQuery,
    PreCheckoutQuery,
    Update,
    BotCommand,
)
from aiogram.utils.markdown import (
    bold, italic, code, pre, text, text_link, text_mention,
    underline, strikethrough, blockquote,
)

from config import settings, list_all_sources, MUSIC_SOURCES, ALL_SOURCES, search_prefix_for
from downloader import (
    DownloadJob,
    search as dl_search,
    extract_info as dl_extract_info,
    extract_lyrics as dl_extract_lyrics,
    download_audio as dl_download_audio,
    embed_metadata as dl_embed_metadata,
    enqueue_download as dl_enqueue_download,
    get_job as dl_get_job,
    list_jobs as dl_list_jobs,
    cancel_job as dl_cancel_job,
    JOBS,
    list_formats as dl_list_formats,
    extract_thumbnail as dl_extract_thumbnail,
)
from auth import (
    create_api_key as auth_create_key,
    list_api_keys as auth_list_keys,
    revoke_api_key as auth_revoke_key,
    patch_api_key as auth_patch_key,
    rotate_api_key as auth_rotate_key,
    get_user_by_telegram,
    set_user_tier,
    get_tier_info,
    list_tiers,
    add_favorite as auth_add_favorite,
    list_favorites as auth_list_favorites,
    remove_favorite as auth_remove_favorite,
    create_schedule as auth_create_schedule,
    list_schedules as auth_list_schedules,
    toggle_schedule as auth_toggle_schedule,
    set_key_scopes as auth_set_key_scopes,
    get_key_scopes as auth_get_key_scopes,
    record_key_usage as auth_record_key_usage,
    get_key_usage as auth_get_key_usage,
    set_download_concurrency as auth_set_download_concurrency,
    get_download_concurrency as auth_get_download_concurrency,
    set_file_type_filter as auth_set_file_type_filter,
    get_file_type_filter as auth_get_file_type_filter,
    set_custom_rate_limit as auth_set_custom_rate_limit,
    get_custom_rate_limit as auth_get_custom_rate_limit,
    create_key_share as auth_create_key_share,
    list_key_shares as auth_list_key_shares,
    write_audit_log as auth_write_audit_log,
    increment_user_counter,
    USERS_FILE,
    _load_users,
)
from native_bindings import (
    make_key as rust_make_key,
    make_token as rust_make_token,
    hash_key as rust_hash_key,
    verify_key_hash as rust_verify_key_hash,
    build_key_record as rust_build_key_record,
    check_quota as rust_check_quota,
    consume_quota as rust_consume_quota,
    detect_source as c_detect_source,
    is_playlist as c_is_playlist,
    calc_progress as c_calc_progress,
    calc_speed as c_calc_speed,
    format_bytes as c_format_bytes,
    extract_youtube_id as c_extract_youtube_id,
    version as c_version,
)

logger = logging.getLogger("videl.telegram_bot")

# ---------------------------------------------------------------------------
# Aiogram Dispatcher + Router (aiogram 3.x pattern)
# ---------------------------------------------------------------------------

dp = Dispatcher()
router = Router()


# ---------------------------------------------------------------------------
# Bot instance (lazy init)
# ---------------------------------------------------------------------------

_bot: Optional[Bot] = None
_bot_lock = asyncio.Lock()
_bot_initialized = False
_polling_active = False


async def get_bot() -> Optional[Bot]:
    global _bot, _bot_initialized
    async with _bot_lock:
        if _bot_initialized:
            return _bot
        token = settings.telegram_bot_token
        if not token:
            logger.warning("TELEGRAM_BOT_TOKEN not set; bot disabled")
            _bot_initialized = True
            return None
        _bot = Bot(
            token=token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        _bot_initialized = True
        logger.info("Telegram Bot (aiogram) initialized with Rich Text UI")
        return _bot


# ---------------------------------------------------------------------------
# User / tier helpers
# ---------------------------------------------------------------------------

def _get_or_create_user(telegram_id: int, username: str = "", first_name: str = "") -> dict:
    u = get_user_by_telegram(telegram_id)
    if u:
        return u
    from auth import create_user
    return create_user(telegram_id=telegram_id, username=username, first_name=first_name)


def _is_owner(telegram_id: int) -> bool:
    return telegram_id == settings.telegram_bot_owner_id


def _is_admin(telegram_id: int) -> bool:
    return _is_owner(telegram_id)


# ---------------------------------------------------------------------------
# URL detection (expanded sources, accelerated with C core)
# ---------------------------------------------------------------------------

URL_PATTERN = re.compile(
    r"https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/playlist\?list=|"
    r"youtube\.com/shorts/|music\.youtube\.com/|"
    r"soundcloud\.com/|open\.spotify\.com/|spotify\.com/|"
    r"music\.apple\.com/|deezer\.com/|bandcamp\.com/|"
    r"tiktok\.com/|vt\.tiktok\.com/|"
    r"instagram\.com/(?:reel|tv|p|stories)/|"
    r"facebook\.com/|fb\.watch/|"
    r"twitter\.com/|x\.com/|"
    r"vimeo\.com/|dailymotion\.com/|"
    r"audius\.co/|audius\.fm/|jiosaavn\.com/)"
    r"[a-zA-Z0-9\-_?=&/%#.]+"
)

SUPPORTED_DOMAINS = {
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "music.youtube.com": "YouTube Music",
    "soundcloud.com": "SoundCloud",
    "open.spotify.com": "Spotify",
    "spotify.com": "Spotify",
    "music.apple.com": "Apple Music",
    "deezer.com": "Deezer",
    "bandcamp.com": "Bandcamp",
    "tiktok.com": "TikTok",
    "vt.tiktok.com": "TikTok",
    "instagram.com": "Instagram",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "twitter.com": "X / Twitter",
    "x.com": "X / Twitter",
    "vimeo.com": "Vimeo",
    "dailymotion.com": "Dailymotion",
    "audius.co": "Audius",
    "audius.fm": "Audius",
    "jiosaavn.com": "JioSaavn",
}


def detect_urls(text: str) -> list[str]:
    return URL_PATTERN.findall(text or "")


def detect_source_from_url(url: str) -> str:
    """Accelerated source detection using C scraper core."""
    idx, name = c_detect_source(url)
    return name


def is_playlist_url(url: str) -> bool:
    return c_is_playlist(url)


# ---------------------------------------------------------------------------
# Rich Text UI helpers (aiogram.utils.markdown)
# ---------------------------------------------------------------------------

def rt_welcome(first_name: str, role: str) -> str:
    """Rich text welcome message."""
    return str(text(
        bold("Welcome, "), text(first_name, "!"),
        "",
        bold("Role: "), text(role),
        "",
        italic("Multi-source media download bot with full API key control."),
        "",
        bold("Quick commands:"),
        code("/search <query>"), " — search media",
        code("/download <url>"), " — download media",
        code("/info <url>"), " — track info",
        code("/formats <url>"), " — list formats",
        code("/keys"), " — manage API keys",
        separator="\n",
    ))


def rt_help(is_admin: bool = False) -> str:
    """Rich text help message."""
    parts = [
        bold("Videl-Api Bot Commands"),
        "",
        code("/start"), " — Welcome & main menu",
        code("/help"), " — Show this help",
        code("/search <query>"), " — Search media across sources",
        code("/download <url>"), " — Download media file",
        code("/info <url>"), " — Get track/album info",
        code("/formats <url>"), " — List available formats",
        code("/lyrics <query>"), " — Search lyrics",
        code("/keys"), " — Manage your API keys",
        code("/key:view <id>"), " — View key details",
        code("/createkey"), " — Create a new API key",
        code("/buy"), " — Upgrade your tier",
        code("/status"), " — Bot status",
        code("/sources"), " — Supported platforms",
        code("/settings"), " — Bot settings",
        code("/playlist"), " — Playlist download",
        code("/history"), " — Download history",
        code("/favorites"), " — Your saved favorites",
        code("/quality"), " — Set download quality",
        code("/convert <url> <fmt>"), " — Convert audio format",
        code("/top <query>"), " — Trending search",
        code("/ping"), " — Check bot latency",
        code("/donate"), " — Support the project",
        code("/schedule <url> <cron>"), " — Schedule recurring download",
    ]
    if is_admin:
        parts.extend([
            "",
            bold("Owner Commands:"),
            code("/admin"), " — Admin panel",
            code("/broadcast <text>"), " — Broadcast to all users",
            code("/users"), " — List all users",
            code("/stats"), " — Bot statistics",
        ])
    return str(text(*parts, separator="\n"))


def rt_tier(tier: str) -> str:
    """Rich text tier message."""
    info = get_tier_info(tier)
    return str(text(
        bold("Your Tier: "), text(tier.upper()),
        "",
        bold("Daily limit: "), text(str(info.get("daily_limit", "∞"))),
        bold("Monthly limit: "), text(str(info.get("monthly_limit", "∞"))),
        bold("Rate limit: "), text(str(info.get("rate_limit", "∞"))),
        "",
        italic("Features: Multi-source search & download • API key management • Download history"),
        separator="\n",
    ))


def rt_key_detail(key: dict, usage: dict) -> str:
    """Rich text API key detail."""
    active = key.get("active", True)
    status_icon = "✅" if active else "❌"
    full_key = key.get("key", key.get("key_prefix", ""))
    return str(text(
        bold("API Key Details"),
        "",
        text(status_icon, " Status: ", "Active" if active else "Inactive"),
        text("Key ID: ", code(key.get("key_id", ""))),
        text("Prefix: ", code(key.get("key_prefix", ""))),
        text("Scopes: ", text(", ".join(key.get("scopes", [])))),
        text("Tier: ", text(key.get("tier", "free"))),
        text("Rate Limit: ", text(str(key.get("rate_limit", "default")))),
        text("Total Requests: ", text(str(usage.get("total_requests", 0)))),
        text("Last Used: ", text(usage.get("last_used", "Never"))),
        text("Created: ", text(str(key.get("created_at", ""))[:16])),
        text("Expires: ", text(str(key.get("expires_at", ""))[:16] if key.get("expires_at") else "Never")),
        text("Label: ", text(key.get("label", "None"))),
        "",
        bold("Full Key:"),
        code(full_key),
        italic("Save it securely — it won't be shown again."),
        separator="\n",
    ))


def rt_download_started(url: str, fmt: Optional[str] = None) -> str:
    """Rich text download started message."""
    parts = [bold("Download Started"), ""]
    parts.append(text("URL: ", code(url[:80])))
    parts.append(text("Status: ", text("Queued")))
    if fmt:
        parts.append(text("Format: ", text(fmt)))
    return str(text(*parts, separator="\n"))


def rt_search_results(query: str, results: list) -> str:
    """Rich text search results."""
    parts = [bold("Search Results"), ""]
    parts.append(text("Query: ", code(query)))
    parts.append("")
    if not results:
        parts.append(italic("No results found."))
    else:
        for i, r in enumerate(results[:10], 1):
            title = r.get("title", "Unknown")
            parts.append(text(f"{i}. ", text(title[:70])))
    parts.append("")
    parts.append(text("Use ", code("/download <url>"), " to download a result."))
    return str(text(*parts, separator="\n"))


def rt_stats(total_users: int, total_downloads: int, total_keys: int, total_gb: float) -> str:
    """Rich text statistics."""
    return str(text(
        bold("Bot Statistics"),
        "",
        text("Total Users: ", text(str(total_users))),
        text("Total Downloads: ", text(str(total_downloads))),
        text("Total API Keys: ", text(str(total_keys))),
        text("Total Data: ", text(f"{total_gb:.2f} GB")),
        separator="\n",
    ))


# ---------------------------------------------------------------------------
# Keyboard builders (Rich Text style buttons)
# ---------------------------------------------------------------------------

def _cb_button(text: str, callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _url_button(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def _keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu_keyboard(is_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [_cb_button("🔍 Search", "cb:search"), _cb_button("📥 Download", "cb:download")],
        [_cb_button("🎵 Info", "cb:info"), _cb_button("📝 Lyrics", "cb:lyrics")],
        [_cb_button("🔑 API Keys", "cb:keys"), _cb_button("📊 Tier", "cb:tier")],
        [_cb_button("💳 Upgrade", "cb:buy"), _cb_button("📋 Playlist", "cb:playlist")],
        [_cb_button("⭐ Favorites", "cb:favorites"), _cb_button("🎛️ Quality", "cb:quality")],
        [_cb_button("📊 Stats", "cb:stats"), _cb_button("⚙️ Settings", "cb:settings")],
        [_cb_button("📡 Sources", "cb:sources"), _cb_button("📢 Status", "cb:status")],
        [_cb_button("🎯 Formats", "cb:formats"), _cb_button("⏰ Schedule", "cb:schedule")],
    ]
    if is_admin:
        rows.append([_cb_button("👑 Admin Panel", "cb:admin")])
    rows.append([_cb_button("❓ Help", "cb:help")])
    return _keyboard(rows)


def tier_keyboard() -> InlineKeyboardMarkup:
    return _keyboard([
        [_cb_button("Free Tier", "cb:tier:free"), _cb_button("Pro Tier", "cb:tier:pro")],
        [_cb_button("Owner Tier", "cb:tier:owner")],
        [_cb_button("⬅️ Back", "cb:menu")],
    ])


def keys_keyboard() -> InlineKeyboardMarkup:
    return _keyboard([
        [_cb_button("📋 List Keys", "cb:key:list"), _cb_button("➕ Create Key", "cb:key:create")],
        [_cb_button("🔄 Rotate Key", "cb:key:rotate"), _cb_button("🗑️ Revoke Key", "cb:key:revoke")],
        [_cb_button("⚙️ Edit Key", "cb:key:edit"), _cb_button("🔗 Share Key", "cb:key:share")],
        [_cb_button("📊 Key Usage", "cb:key:usage"), _cb_button("🔒 Toggle Active", "cb:key:toggle")],
        [_cb_button("⬅️ Back", "cb:menu")],
    ])


def admin_keyboard() -> InlineKeyboardMarkup:
    return _keyboard([
        [_cb_button("👥 Users", "cb:admin:users"), _cb_button("📊 Stats", "cb:admin:stats")],
        [_cb_button("📢 Broadcast", "cb:admin:broadcast"), _cb_button("🔑 All Keys", "cb:admin:keys")],
        [_cb_button("⚙️ System", "cb:admin:system"), _cb_button("📋 All Users", "cb:admin:allusers")],
        [_cb_button("⬅️ Back", "cb:menu")],
    ])


def settings_keyboard() -> InlineKeyboardMarkup:
    return _keyboard([
        [_cb_button("🌐 Language", "cb:settings:lang"), _cb_button("🔔 Notifications", "cb:settings:notify")],
        [_cb_button("⬅️ Back", "cb:menu")],
    ])


def quality_keyboard(current: str = "best") -> InlineKeyboardMarkup:
    marks = {"best": "🟢", "high": "🟡", "medium": "🟠", "low": "🔴"}
    return _keyboard([
        [_cb_button(f"{marks['best']} Best", "cb:quality:best"), _cb_button(f"{marks['high']} High", "cb:quality:high")],
        [_cb_button(f"{marks['medium']} Medium", "cb:quality:medium"), _cb_button(f"{marks['low']} Low", "cb:quality:low")],
        [_cb_button("⬅️ Menu", "cb:menu")],
    ])


# ---------------------------------------------------------------------------
# Message helpers
# ---------------------------------------------------------------------------

async def _send_message(bot: Bot, chat_id: int | str, text_str: str, reply_markup=None, parse_mode=ParseMode.HTML) -> None:
    try:
        await bot.send_message(chat_id=chat_id, text=text_str, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception as exc:
        logger.error("send_message failed: %s", exc)


async def _edit_message(bot: Bot, chat_id: int | str, message_id: int, text_str: str, reply_markup=None) -> None:
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text_str, reply_markup=reply_markup, parse_mode=ParseMode.HTML)
    except Exception as exc:
        logger.error("edit_message_text failed: %s", exc)


async def _send_invoice(bot: Bot, chat_id: int | str, **kwargs) -> None:
    try:
        await bot.send_invoice(chat_id=chat_id, **kwargs)
    except Exception as exc:
        logger.error("send_invoice failed: %s", exc)


async def _send_owner_message(bot: Bot, text_str: str) -> None:
    owner_id = settings.telegram_bot_owner_id
    if owner_id:
        await _send_message(bot, owner_id, text_str)


async def _send_owner_log(bot: Bot, text_str: str) -> None:
    await _send_owner_message(bot, f"<b>Bot Log:</b>\n{text_str}")


async def _answer_callback_query(bot: Bot, callback_query_id: str, text: Optional[str] = None, show_alert: bool = False) -> None:
    try:
        await bot.answer_callback_query(callback_query_id=callback_query_id, text=text or "", show_alert=show_alert)
    except Exception as exc:
        logger.error("answer_callback_query failed: %s", exc)


async def _answer_inline_query(bot: Bot, inline_query_id: str, results: list, cache_time: int = 300) -> None:
    try:
        await bot.answer_inline_query(inline_query_id=inline_query_id, results=results, cache_time=cache_time)
    except Exception as exc:
        logger.error("answer_inline_query failed: %s", exc)


async def _answer_pre_checkout_query(bot: Bot, pre_checkout_query_id: str, ok: bool = True, error_message: Optional[str] = None) -> None:
    try:
        await bot.answer_pre_checkout_query(pre_checkout_query_id=pre_checkout_query_id, ok=ok, error_message=error_message)
    except Exception as exc:
        logger.error("answer_pre_checkout_query failed: %s", exc)


async def _safe(handler_name: str, coro) -> None:
    try:
        await coro
    except Exception as exc:
        logger.error("Handler %s failed: %s\n%s", handler_name, exc, traceback.format_exc())


# ---------------------------------------------------------------------------
# User extraction
# ---------------------------------------------------------------------------

def _extract_user_from_message(message: Message) -> dict:
    chat = message.chat
    from_user = message.from_user
    tg_id = from_user.id if from_user else 0
    username = from_user.username if from_user else ""
    first_name = from_user.first_name if from_user else ""
    chat_id = chat.id if chat else 0
    return {
        "telegram_id": tg_id,
        "username": username,
        "first_name": first_name,
        "chat_id": chat_id,
    }


def _extract_user_from_callback(callback: CallbackQuery) -> dict:
    from_user = callback.from_user
    chat = callback.message.chat if callback.message else None
    tg_id = from_user.id if from_user else 0
    username = from_user.username if from_user else ""
    first_name = from_user.first_name if from_user else ""
    chat_id = chat.id if chat else 0
    return {
        "telegram_id": tg_id,
        "username": username,
        "first_name": first_name,
        "chat_id": chat_id,
    }


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    user = _extract_user_from_message(message)
    _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    is_admin = _is_admin(user["telegram_id"])
    is_owner = _is_owner(user["telegram_id"])
    role = "Owner" if is_owner else ("Admin" if is_admin else "Free")
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        rt_welcome(user["first_name"], role),
        reply_markup=main_menu_keyboard(is_admin),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    user = _extract_user_from_message(message)
    is_admin = _is_admin(user["telegram_id"])
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        rt_help(is_admin),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("tier"))
async def cmd_tier(message: Message) -> None:
    user = _extract_user_from_message(message)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        rt_tier(u.get("tier", "free")),
        reply_markup=tier_keyboard(),
    )


@router.message(Command("search"))
async def cmd_search(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    query = parts[1] if len(parts) > 1 else ""
    if not query:
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "Usage: " + code("/search <query>") + "\nExample: " + code("/search never gonna give you up"),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    await _do_search(user, query, message.message_id, message.chat.id, message.bot)


@router.message(Command("download"))
async def cmd_download(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    url = parts[1] if len(parts) > 1 else ""
    if not url:
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "Usage: " + code("/download <url>") + "\nExample: " + code("/download https://youtu.be/xxx"),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    await _do_download(user, url, message.chat.id, message.bot)


@router.message(Command("formats"))
async def cmd_formats(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    url = parts[1] if len(parts) > 1 else ""
    if not url:
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "Usage: " + code("/formats <url>") + "\nExample: " + code("/formats https://youtu.be/xxx"),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    bot = await get_bot()
    if not bot:
        return
    await _send_message(bot, user["chat_id"], italic("🔍 Fetching available formats..."))
    try:
        formats = await dl_list_formats(url)
    except Exception as exc:
        logger.error("list_formats failed: %s", exc)
        formats = []
    lines = [bold("Available Formats"), "", text("URL: ", code(url[:80])), ""]
    if not formats:
        lines.append(italic("No formats found or extraction failed."))
    else:
        for f in formats[:15]:
            fid = f.get("format_id", "?")
            ext = f.get("ext", "?")
            quality = f.get("quality") or f.get("resolution") or "?"
            vcodec = f.get("vcodec", "none")
            acodec = f.get("acodec", "none")
            filesize = f.get("filesize") or f.get("filesize_approx") or 0
            size_str = c_format_bytes(filesize) if filesize else "?"
            lines.append(text(f"• {fid} | {ext} | {quality} | {vcodec}/{acodec} | {size_str}"))
    lines.append("")
    lines.append(text("Use ", code("/download <url>"), " to download with best quality."))
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("info"))
async def cmd_info(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    query = parts[1] if len(parts) > 1 else ""
    if not query:
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "Usage: " + code("/info <url>") + "\nExample: " + code("/info https://youtu.be/xxx"),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    await _do_info(user, query, message.chat.id, message.bot)


@router.message(Command("lyrics"))
async def cmd_lyrics(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    query = parts[1] if len(parts) > 1 else ""
    if not query:
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "Usage: " + code("/lyrics <query>") + "\nExample: " + code("/lyrics never gonna give you up"),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    await _do_lyrics(user, query, message.chat.id, message.bot)


@router.message(Command("key"))
async def cmd_key(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    key_id = parts[1] if len(parts) > 1 else ""
    if key_id:
        await _do_key_detail(user, key_id, message.chat.id, message.bot)
    else:
        u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
        keys = u.get("keys", [])
        lines = [bold(f"Your API Keys ({len(keys)})"), ""]
        if not keys:
            lines.append(italic("No keys yet. Create one with /createkey or the button below."))
        else:
            for k in keys[:10]:
                status = "✅" if k.get("active", True) else "❌"
                lines.append(text(f"{status} ", code(str(k.get('key_prefix', k.get('key_id', '')))[:12]) + "…"))
                lines.append(text(f"   {k.get('tier', 'free')} | {', '.join(k.get('scopes', []))} | {k.get('usage_count', 0)} reqs"))
        lines.append("")
        lines.append(text("Use ", code("/key:view <key_id>"), " for details or ", code("/createkey"), " to generate a new key."))
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=keys_keyboard(),
    )


@router.message(Command("key:view"))
async def cmd_key_view(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    key_id = parts[1] if len(parts) > 1 else ""
    if not key_id:
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            "Usage: " + code("/key:view <key_id>") + "\nExample: " + code("/key:view abc123def456"),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    await _do_key_detail(user, key_id, message.chat.id, message.bot)


@router.message(Command("createkey"))
async def cmd_createkey(message: Message) -> None:
    user = _extract_user_from_message(message)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    tier = u.get("tier", "free")
    tier_info = get_tier_info(tier)
    try:
        key = auth_create_key(owner_id=user["telegram_id"], scopes=tier_info["scopes"], label=f"Telegram key {user['telegram_id']}")
    except Exception as exc:
        logger.error("create_api_key failed: %s", exc)
        key = None
    bot = await get_bot()
    if not bot:
        return
    if key:
        await _send_message(
            bot,
            user["chat_id"],
            str(text(
                bold("API Key Created"),
                "",
                code(str(key.get("key", ""))),
                text("Key ID: ", code(str(key.get("key_id", "")))),
                text("Scopes: ", text(", ".join(key.get("scopes", [])))),
                italic("Save it securely — it won't be shown again."),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
    else:
        await _send_message(
            bot,
            user["chat_id"],
            "Failed to create API key. Please try again later.",
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.message(Command("buy"))
async def cmd_buy(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    tiers = list_tiers()
    lines = [bold("Upgrade Tier"), "", text("Choose your tier:"), ""]
    for t in tiers:
        lines.append(text(f"• {t['tier'].upper()}: ", text(f"{t.get('daily_limit', '∞')}/day, {t.get('monthly_limit', '∞')}/month")))
    lines.append("")
    lines.append(italic("Contact the owner to upgrade your tier."))
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(
            bold("Bot Status"),
            "",
            text("✅ ", text("Online")),
            text("Sources: YouTube, SoundCloud, Spotify, Apple Music, Deezer, Bandcamp, TikTok, Instagram, Facebook, Twitter/X, Vimeo, Dailymotion, Audius, JioSaavn"),
            separator="\n",
        )),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("sources"))
async def cmd_sources(message: Message) -> None:
    user = _extract_user_from_message(message)
    sources = list_all_sources()
    lines = [bold("Supported Platforms"), ""]
    music = [s for s in sources if s["type"] == "music"]
    anime = [s for s in sources if s["type"] == "anime"]
    manga = [s for s in sources if s["type"] == "manga"]
    media = [s for s in sources if s["type"] == "media"]
    if music:
        lines.append(bold("🎵 Music"))
        for s in music:
            lines.append(text(f"• {s['name']}"))
    if anime:
        lines.append("")
        lines.append(bold("📺 Anime"))
        for s in anime:
            lines.append(text(f"• {s['name']}"))
    if manga:
        lines.append("")
        lines.append(bold("📖 Manga"))
        for s in manga:
            lines.append(text(f"• {s['name']}"))
    if media:
        lines.append("")
        lines.append(bold("🎬 Media"))
        for s in media:
            lines.append(text(f"• {s['name']}"))
    lines.append("")
    lines.append(italic("Auto-detection: paste any URL from these platforms in chat and I'll offer to download it."))
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(bold("Settings"), "", text("Choose an option:"), separator="\n")),
        reply_markup=settings_keyboard(),
    )


@router.message(Command("playlist"))
async def cmd_playlist(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(bold("Playlist Download"), "", text("Send a playlist URL to download all tracks."), separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("history"))
async def cmd_history(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    jobs = dl_list_jobs(user["telegram_id"])
    lines = [bold("Recent Downloads"), ""]
    if not jobs:
        lines.append(italic("No downloads yet."))
    else:
        for j in jobs[:10]:
            status_icon = "✅" if j.get("status") == "completed" else ("❌" if j.get("status") == "failed" else "⏳")
            lines.append(text(f"{status_icon} ", text(str(j.get('url', ''))[:60]), text(f" — {j.get('status', 'unknown')}")))
    lines.append("")
    lines.append(text("Use ", code("/download <url>"), " to start a new download."))
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("notify"))
async def cmd_notify(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(bold("Notifications"), "", italic("Notification settings coming soon."), separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("feedback"))
async def cmd_feedback(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    feedback_text = parts[1] if len(parts) > 1 else ""
    bot = await get_bot()
    if not bot:
        return
    if feedback_text:
        await _send_owner_message(bot, f"<b>Feedback from {user['first_name']} ({user['telegram_id']}):</b>\n{feedback_text}")
        await _send_message(
            bot,
            user["chat_id"],
            "Thank you for your feedback!",
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
    else:
        await _send_message(
            bot,
            user["chat_id"],
            "Usage: " + code("/feedback <your message>"),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.message(Command("language"))
async def cmd_language(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(bold("Language"), "", text("Select your language:"), separator="\n")),
        reply_markup=_keyboard([
            [_cb_button("English", "cb:lang:en"), _cb_button("Español", "cb:lang:es")],
            [_cb_button("Français", "cb:lang:fr"), _cb_button("中文", "cb:lang:zh")],
            [_cb_button("⬅️ Back", "cb:settings")],
        ]),
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    user = _extract_user_from_message(message)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "⛔ Owner-only command.",
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(bold("Admin Panel"), "", text("Owner-only management:"), separator="\n")),
        reply_markup=admin_keyboard(),
    )


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message) -> None:
    user = _extract_user_from_message(message)
    if not _is_admin(user["telegram_id"]):
        return
    text = message.text or ""
    parts = text.split(None, 1)
    broadcast_text = parts[1] if len(parts) > 1 else ""
    bot = await get_bot()
    if not bot:
        return
    if not broadcast_text:
        await _send_message(
            bot,
            user["chat_id"],
            "Usage: " + code("/broadcast <message>"),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    users = _load_users()
    count = 0
    for u in users:
        try:
            await bot.send_message(chat_id=u["telegram_id"], text=f"<b>Broadcast:</b>\n{broadcast_text}", parse_mode=ParseMode.HTML)
            count += 1
        except Exception:
            pass
    await _send_message(
        bot,
        user["chat_id"],
        f"Broadcast sent to {count} users.",
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("users"))
async def cmd_users(message: Message) -> None:
    user = _extract_user_from_message(message)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "⛔ Owner-only command.",
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    users = _load_users()
    lines = [bold("All Users"), "", text(f"Total: {len(users)}"), ""]
    for u in users[:50]:
        lines.append(text(f"• {u.get('first_name', 'User')} ({u.get('telegram_id')}) — {u.get('tier', 'free')}"))
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    user = _extract_user_from_message(message)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if bot:
            await _send_message(
                bot,
                user["chat_id"],
                "⛔ Owner-only command.",
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        return
    users = _load_users()
    total_downloads = sum(u.get("download_count", 0) for u in users)
    total_keys = sum(len(u.get("keys", [])) for u in users)
    total_bytes = sum(u.get("monthly_bytes", 0) for u in users)
    gb = total_bytes / (1024 ** 3)
    await _send_message(
        bot,
        user["chat_id"],
        rt_stats(len(users), total_downloads, total_keys, gb),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


# ---------------------------------------------------------------------------
# Feature commands
# ---------------------------------------------------------------------------

@router.message(Command("batch"))
async def cmd_batch(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    urls_text = parts[1] if len(parts) > 1 else ""
    urls = [u.strip() for u in urls_text.replace("\n", " ").split() if u.strip()]
    if not urls:
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            "Usage: " + code("/batch <url1> <url2> ...") + "\nExample: " + code("/batch https://youtu.be/xxx https://youtu.be/yyy"),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    bot = await get_bot()
    if not bot:
        return
    increment_user_counter(user["telegram_id"], "download_count", len(urls))
    lines = [bold("Batch Download"), "", text(f"Queued {len(urls)} URL(s):"), ""]
    for u in urls[:10]:
        src = detect_source_from_url(u)
        lines.append(text(f"• {u[:70]} ({src})"))
    if len(urls) > 10:
        lines.append(text(f"... and {len(urls) - 10} more."))
    lines.append("")
    lines.append(italic("Downloads are processing in the background."))
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("recent"))
async def cmd_recent(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    jobs = dl_list_jobs(user["telegram_id"])
    lines = [bold("Recent Downloads"), ""]
    if not jobs:
        lines.append(italic("No recent downloads."))
    else:
        for j in jobs[:10]:
            status_icon = "✅" if j.get("status") == "completed" else ("❌" if j.get("status") == "failed" else "⏳")
            lines.append(text(f"{status_icon} ", text(str(j.get('url', ''))[:60]), text(f" — {j.get('status', 'unknown')}")))
    lines.append("")
    lines.append(text("Use ", code("/batch"), " to download multiple URLs at once."))
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("platforms"))
async def cmd_platforms(message: Message) -> None:
    user = _extract_user_from_message(message)
    sources = list_all_sources()
    lines = [bold("Supported Platforms"), ""]
    music = [s for s in sources if s["type"] == "music"]
    anime = [s for s in sources if s["type"] == "anime"]
    manga = [s for s in sources if s["type"] == "manga"]
    media = [s for s in sources if s["type"] == "media"]
    if music:
        lines.append(bold("🎵 Music"))
        for s in music:
            lines.append(text(f"• {s['name']}"))
    if anime:
        lines.append("")
        lines.append(bold("📺 Anime"))
        for s in anime:
            lines.append(text(f"• {s['name']}"))
    if manga:
        lines.append("")
        lines.append(bold("📖 Manga"))
        for s in manga:
            lines.append(text(f"• {s['name']}"))
    if media:
        lines.append("")
        lines.append(bold("🎬 Media"))
        for s in media:
            lines.append(text(f"• {s['name']}"))
    lines.append("")
    lines.append(italic("Auto-detection: paste any URL from these platforms in chat and I'll offer to download it."))
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("favorites"))
async def cmd_favorites(message: Message) -> None:
    user = _extract_user_from_message(message)
    favs = auth_list_favorites(user["telegram_id"])
    lines = [bold(f"Your Favorites ({len(favs)})"), ""]
    if not favs:
        lines.append(italic("No favorites yet. Save URLs from search or paste them here."))
    else:
        for f in favs[:20]:
            lines.append(text(f"• {str(f.get('title', 'Unknown'))[:60]}"))
            lines.append(text(f"  {code(str(f.get('url', ''))[:80])}"))
    lines.append("")
    lines.append(text("Tap a favorite to re-download."))
    bot = await get_bot()
    if not bot:
        return
    buttons = []
    for f in favs[:5]:
        buttons.append([_cb_button(f"⭐ {f.get('title', 'Unknown')[:30]}", f"cb:fav:dl:{f.get('url', '')}")])
    buttons.append([_cb_button("⬅️ Menu", "cb:menu")])
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard(buttons),
    )


@router.message(Command("quality"))
async def cmd_quality(message: Message) -> None:
    user = _extract_user_from_message(message)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    current = u.get("download_quality", "best")
    quality_map = {"best": "🟢 Best Quality", "high": "🟡 High Quality", "medium": "🟠 Medium Quality", "low": "🔴 Low Quality (audio only)"}
    lines = [
        bold("Download Quality"),
        "",
        text("Current: ", text(quality_map.get(current, current))),
        "",
        text("Choose your preferred quality:"),
    ]
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(*lines, separator="\n")),
        reply_markup=quality_keyboard(current),
    )


@router.message(Command("convert"))
async def cmd_convert(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 2)
    if len(parts) < 3:
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            str(text(
                bold("Convert Audio"),
                "",
                text("Usage: ", code("/convert <url> <format>")),
                text("Example: ", code("/convert https://youtu.be/xxx mp3")),
                text("Supported: ", code("mp3, m4a, opus, flac, wav, aac, ogg")),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    url = parts[1]
    fmt = parts[2].lower()
    allowed = {"mp3", "m4a", "opus", "flac", "wav", "aac", "ogg"}
    if fmt not in allowed:
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            f"❌ Format '{fmt}' not supported. Use: {', '.join(sorted(allowed))}",
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    await _do_download(user, url, message.chat.id, message.bot, convert_format=fmt)


@router.message(Command("top"))
async def cmd_top(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 1)
    query = parts[1] if len(parts) > 1 else "music"
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(
            bold(f"🔥 Trending: {query}"),
            "",
            italic("Use /search <query> to find popular tracks, then /download <url> to download."),
            separator="\n",
        )),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("ping"))
async def cmd_ping(message: Message) -> None:
    import time as _time
    start = _time.time()
    bot = await get_bot()
    if not bot:
        return
    sent = await bot.send_message(chat_id=message.chat.id, text="🏓 Pinging...")
    elapsed = int((_time.time() - start) * 1000)
    await bot.edit_message_text(
        chat_id=message.chat.id,
        message_id=sent.message_id,
        text=f"🏓 Pong! {elapsed}ms",
    )


@router.message(Command("donate"))
async def cmd_donate(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(
            bold("❤️ Support Videl-Api"),
            "",
            text("Help keep the service running:"),
            text("• ", text("Upgrade your tier: ", code("/buy"))),
            text("• ", text("Share with friends")),
            text("• ", text("Report bugs and suggest features")),
            separator="\n",
        )),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(Command("schedule"))
async def cmd_schedule(message: Message) -> None:
    user = _extract_user_from_message(message)
    text = message.text or ""
    parts = text.split(None, 2)
    if len(parts) < 3:
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            str(text(
                bold("Schedule Download"),
                "",
                text("Usage: ", code("/schedule <url> <cron>")),
                text("Example: ", code('/schedule https://youtu.be/xxx "0 2 * * *"')),
                text("Runs daily at 2 AM UTC."),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    url = parts[1]
    cron = parts[2]
    try:
        auth_create_schedule(url=url, cron_expression=cron, user_id=user["telegram_id"])
    except Exception as exc:
        logger.error("create_schedule failed: %s", exc)
        bot = await get_bot()
        if not bot:
            return
        await _send_message(
            bot,
            user["chat_id"],
            f"Failed to schedule download: {exc}",
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        str(text(
            bold("Scheduled!"),
            "",
            text("URL: ", code(url[:60])),
            text("Cron: ", code(cron)),
            italic("The download will run automatically."),
            separator="\n",
        )),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


@router.message(F.text)
async def cmd_autodetect(message: Message) -> None:
    """Auto-detect media URLs in plain text messages."""
    text = message.text or ""
    if text.startswith("/"):
        return

    urls = detect_urls(text)
    if not urls:
        return

    user = _extract_user_from_message(message)
    source_name = detect_source_from_url(urls[0])
    is_playlist = is_playlist_url(urls[0])

    bot = await get_bot()
    if not bot:
        return

    lines = [
        bold("🔗 URL Detected"),
        "",
        text(f"Found {len(urls)} link(s) from {source_name}:"),
        "",
    ]
    for u in urls[:5]:
        lines.append(text(f"• {u[:80]}"))
    if len(urls) > 5:
        lines.append(text(f"... and {len(urls) - 5} more."))
    lines.append("")
    if is_playlist:
        lines.append("📋 This looks like a playlist!")
    else:
        lines.append("📥 Download this link?")
    lines.append("")
    lines.append(text("Use ", code("/download <URL>"), " to download, or ", code("/batch"), " to download all at once."))

    buttons = []
    for u in urls[:3]:
        buttons.append([_cb_button("⬇️ Download", f"cb:dl:{u}")])
    buttons.append([_cb_button("⬅️ Menu", "cb:menu")])

    await _send_message(
        bot,
        message.chat.id,
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard(buttons),
    )


# ---------------------------------------------------------------------------
# API Key Detail View
# ---------------------------------------------------------------------------

async def _do_key_detail(user: dict, key_id: str, chat_id: int | str, bot: Bot) -> None:
    """Show detailed view of an API key."""
    keys = auth_list_keys(user["telegram_id"])
    key = None
    for k in keys:
        if k.get("key_id") == key_id or k.get("key_prefix", "")[:12] == key_id[:12]:
            key = k
            break
    if not key:
        await _send_message(
            bot,
            chat_id,
            f"❌ Key not found: {key_id}",
            reply_markup=_keyboard([[_cb_button("⬅️ Back", "cb:key:list")]]),
        )
        return

    usage = auth_get_key_usage(key_id) or {}
    scopes = key.get("scopes", [])
    active = key.get("active", True)
    status_icon = "✅" if active else "❌"

    await _send_message(
        bot,
        chat_id,
        rt_key_detail(key, usage),
        reply_markup=_keyboard([
            [_cb_button("🔄 Rotate", f"cb:key:rotate:{key_id}"), _cb_button("🗑️ Revoke", f"cb:key:revoke:{key_id}")],
            [_cb_button(f"🔒 {'Disable' if active else 'Enable'}", f"cb:key:toggle:{key_id}"), _cb_button("✏️ Edit Label", f"cb:key:editlabel:{key_id}")],
            [_cb_button("📊 Usage Stats", f"cb:key:stats:{key_id}"), _cb_button("🔗 Share", f"cb:key:share:{key_id}")],
            [_cb_button("⬅️ Back", "cb:key:list")],
        ]),
    )


# ---------------------------------------------------------------------------
# Background download flow
# ---------------------------------------------------------------------------

async def _do_search(user: dict, query: str, message_id: Optional[int], chat_id: int | str, bot: Bot) -> None:
    try:
        results = dl_search(query)
    except Exception as exc:
        logger.error("search failed: %s", exc)
        results = []
    await _send_message(
        bot,
        chat_id,
        rt_search_results(query, results),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


async def _do_download(user: dict, url: str, chat_id: int | str, bot: Bot, convert_format: Optional[str] = None) -> None:
    try:
        job = DownloadJob(url=url, user_id=user["telegram_id"], convert_format=convert_format)
        dl_enqueue_download(job)
        increment_user_counter(user["telegram_id"], "download_count", 1)
    except Exception as exc:
        logger.error("enqueue_download failed: %s", exc)
        await _send_message(
            bot,
            chat_id,
            f"Failed to start download: {exc}",
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )
        return
    fmt_note = f"\nFormat: {convert_format}" if convert_format else ""
    await _send_message(
        bot,
        chat_id,
        rt_download_started(url, convert_format),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


async def _do_info(user: dict, query: str, chat_id: int | str, bot: Bot) -> None:
    try:
        info = dl_extract_info(query)
    except Exception as exc:
        logger.error("extract_info failed: %s", exc)
        info = {}
    lines = [bold("Track Info"), "", text("URL: ", code(query[:80])), ""]
    if not info:
        lines.append(italic("No info available."))
    else:
        for k, v in list(info.items())[:10]:
            lines.append(text(f"• {k}: ", text(str(v)[:80])))
    lines.append("")
    lines.append(text("Use ", code("/download <url>"), " to download this track."))
    await _send_message(
        bot,
        chat_id,
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


async def _do_lyrics(user: dict, query: str, chat_id: int | str, bot: Bot) -> None:
    try:
        lyrics = dl_extract_lyrics(query)
    except Exception as exc:
        logger.error("extract_lyrics failed: %s", exc)
        lyrics = ""
    lines = [bold("Lyrics"), "", text("Query: ", code(query[:80])), ""]
    lines.append(lyrics or "No lyrics found.")
    lines.append("")
    await _send_message(
        bot,
        chat_id,
        str(text(*lines, separator="\n")),
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


# ---------------------------------------------------------------------------
# Callback query handlers
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "cb:menu")
async def cb_menu(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    is_admin = _is_admin(user["telegram_id"])
    is_owner = _is_owner(user["telegram_id"])
    role = "Owner" if is_owner else ("Admin" if is_admin else "Free")
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            rt_welcome(user["first_name"], role),
            reply_markup=main_menu_keyboard(is_admin),
        )


@router.callback_query(F.data == "cb:help")
async def cb_help(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    is_admin = _is_admin(user["telegram_id"])
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            rt_help(is_admin),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:tier")
async def cb_tier(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            rt_tier(u.get("tier", "free")),
            reply_markup=tier_keyboard(),
        )


@router.callback_query(F.data == "cb:keys")
async def cb_keys(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    lines = [bold(f"Your API Keys ({len(keys)})"), ""]
    if not keys:
        lines.append(italic("No keys yet."))
    else:
        for k in keys[:10]:
            status = "✅" if k.get("active", True) else "❌"
            lines.append(text(f"{status} ", code(str(k.get('key_prefix', k.get('key_id', '')))[:12]) + "…"))
            lines.append(text("   " + str(k.get('tier', 'free')) + " | " + ", ".join(k.get('scopes', [])) + " | " + str(k.get('usage_count', 0)) + " reqs"))
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(*lines, separator="\n")),
            reply_markup=keys_keyboard(),
        )


@router.callback_query(F.data == "cb:key:list")
async def cb_key_list(callback: CallbackQuery) -> None:
    await cb_keys(callback)


@router.callback_query(F.data == "cb:key:create")
async def cb_key_create(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    tier = u.get("tier", "free")
    tier_info = get_tier_info(tier)
    try:
        key = auth_create_key(owner_id=user["telegram_id"], scopes=tier_info["scopes"], label=f"Telegram key {user['telegram_id']}")
    except Exception as exc:
        logger.error("create_api_key failed: %s", exc)
        key = None
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        if key:
            await _edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                str(text(
                    bold("API Key Created"),
                    "",
                    code(str(key.get("key", ""))),
                    text("Key ID: ", code(str(key.get("key_id", "")))),
                    text("Scopes: ", text(", ".join(key.get("scopes", [])))),
                    italic("Save it securely — it won't be shown again."),
                    separator="\n",
                )),
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )
        else:
            await _edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                "Failed to create API key.",
                reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
            )


@router.callback_query(F.data.startswith("cb:key:view:"))
async def cb_key_view(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:view:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    await _do_key_detail(user, key_id, user["chat_id"], bot)


@router.callback_query(F.data.startswith("cb:key:rotate:"))
async def cb_key_rotate_detail(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:rotate:"):]
    bot = await get_bot()
    if not bot:
        return
    try:
        new_key = auth_rotate_key(owner_id=user["telegram_id"], key_id=key_id)
    except Exception as exc:
        logger.error("rotate_api_key failed: %s", exc)
        new_key = None
    if new_key:
        await _answer_callback_query(bot, callback.id, "Key rotated")
        msg = callback.message
        if msg:
            await _edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                str(text(
                    bold("API Key Rotated"),
                    "",
                    code(str(new_key.get("key", ""))),
                    italic("Old key revoked. Save new key securely."),
                    separator="\n",
                )),
                reply_markup=_keyboard([[_cb_button("⬅️ Back", "cb:key:list")]]),
            )
    else:
        await _answer_callback_query(bot, callback.id, "Failed to rotate key", show_alert=True)


@router.callback_query(F.data.startswith("cb:key:revoke:"))
async def cb_key_revoke_detail(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:revoke:"):]
    bot = await get_bot()
    if not bot:
        return
    try:
        auth_revoke_key(owner_id=user["telegram_id"], api_key=key_id)
    except Exception as exc:
        logger.error("revoke_api_key failed: %s", exc)
    await _answer_callback_query(bot, callback.id, "Key revoked")
    msg = callback.message
    if msg:
        await cb_keys(callback)


@router.callback_query(F.data == "cb:key:revoke")
async def cb_key_revoke(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    if not keys:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "No keys to revoke", show_alert=True)
        return
    key_id = keys[0].get("key_id")
    try:
        auth_revoke_key(owner_id=user["telegram_id"], api_key=key_id)
    except Exception as exc:
        logger.error("revoke_api_key failed: %s", exc)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Key revoked")
    msg = callback.message
    if msg:
        await cb_keys(callback)


@router.callback_query(F.data.startswith("cb:key:toggle:"))
async def cb_key_toggle_detail(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:toggle:"):]
    bot = await get_bot()
    if not bot:
        return
    keys = auth_list_keys(user["telegram_id"])
    key = next((k for k in keys if k.get("key_id") == key_id), None)
    if not key:
        await _answer_callback_query(bot, callback.id, "Key not found", show_alert=True)
        return
    new_active = not key.get("active", True)
    try:
        auth_patch_key(owner_id=user["telegram_id"], key_id=key_id, active=new_active)
    except Exception as exc:
        logger.error("patch_api_key failed: %s", exc)
        await _answer_callback_query(bot, callback.id, "Failed to toggle", show_alert=True)
        return
    await _answer_callback_query(bot, callback.id, f"Key {'enabled' if new_active else 'disabled'}")
    await cb_key_view(callback)


@router.callback_query(F.data == "cb:key:toggle")
async def cb_key_toggle(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    if not keys:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "No keys to toggle", show_alert=True)
        return
    key_id = keys[0].get("key_id")
    callback.data = f"cb:key:toggle:{key_id}"
    await cb_key_toggle_detail(callback)


@router.callback_query(F.data.startswith("cb:key:editlabel:"))
async def cb_key_edit_label(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:editlabel:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Use /key:edit <key_id> <label>", show_alert=True)


@router.callback_query(F.data.startswith("cb:key:stats:"))
async def cb_key_stats(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:stats:"):]
    usage = auth_get_key_usage(key_id) or {}
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold("Key Usage Stats"),
                "",
                text("Key ID: ", code(key_id)),
                text("Total Requests: ", text(str(usage.get("total_requests", 0)))),
                text("Last Used: ", text(usage.get("last_used", "Never"))),
                text("Created: ", text(str(usage.get("created_at", ""))[:16])),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Back", f"cb:key:view:{key_id}")]]),
        )


@router.callback_query(F.data.startswith("cb:key:share:"))
async def cb_key_share(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    key_id = callback.data[len("cb:key:share:"):]
    bot = await get_bot()
    if not bot:
        return
    try:
        share = auth_create_key_share(key_id=key_id, expires_in_hours=24)
    except Exception as exc:
        logger.error("create_key_share failed: %s", exc)
        share = None
    if share:
        await _answer_callback_query(bot, callback.id, "Share link created")
        msg = callback.message
        if msg:
            await _edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                str(text(
                    bold("Key Share Link"),
                    "",
                    text("URL: ", code(share.get("share_url", ""))),
                    text("Expires: ", text(str(share.get("expires_at", ""))[:16])),
                    text("Max Uses: ", text(str(share.get("max_uses", "Unlimited")))),
                    separator="\n",
                )),
                reply_markup=_keyboard([[_cb_button("⬅️ Back", f"cb:key:view:{key_id}")]]),
            )
    else:
        await _answer_callback_query(bot, callback.id, "Failed to create share", show_alert=True)


@router.callback_query(F.data == "cb:key:share")
async def cb_key_share_list(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    if not keys:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "No keys to share", show_alert=True)
        return
    key_id = keys[0].get("key_id")
    callback.data = f"cb:key:share:{key_id}"
    await cb_key_share(callback)


@router.callback_query(F.data == "cb:key:usage")
async def cb_key_usage(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    if not keys:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "No keys", show_alert=True)
        return
    key_id = keys[0].get("key_id")
    callback.data = f"cb:key:stats:{key_id}"
    await cb_key_stats(callback)


@router.callback_query(F.data == "cb:key:edit")
async def cb_key_edit(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    keys = u.get("keys", [])
    if not keys:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "No keys to edit", show_alert=True)
        return
    key_id = keys[0].get("key_id")
    callback.data = f"cb:key:view:{key_id}"
    await cb_key_view(callback)


@router.callback_query(F.data == "cb:buy")
async def cb_buy(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Upgrade Tier"), "", text("Contact the owner to upgrade your tier."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:search")
async def cb_search(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Search"), "", text("Use ", code("/search <query>"), " to search media across sources."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:download")
async def cb_download(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Download"), "", text("Use ", code("/download <url>"), " to download media."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:info")
async def cb_info(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Info"), "", text("Use ", code("/info <url>"), " to get track/album info."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:lyrics")
async def cb_lyrics(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Lyrics"), "", text("Use ", code("/lyrics <query>"), " to search lyrics."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:formats")
async def cb_formats(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Formats"), "", text("Use ", code("/formats <url>"), " to list available download formats."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:status")
async def cb_status(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold("Bot Status"),
                "",
                text("✅ ", text("Online")),
                text("Sources: YouTube, SoundCloud, Spotify, Apple Music, Deezer, Bandcamp, TikTok, Instagram, Facebook, Twitter/X, Vimeo, Dailymotion, Audius, JioSaavn"),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:sources")
async def cb_sources(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    sources = list_all_sources()
    lines = [bold("Supported Platforms"), ""]
    for s in sources:
        lines.append(text(f"• {s['name']}"))
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(*lines, separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:settings")
async def cb_settings(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Settings"), "", text("Choose an option:"), separator="\n")),
            reply_markup=settings_keyboard(),
        )


@router.callback_query(F.data == "cb:settings:notify")
async def cb_settings_notify(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Notifications coming soon")


@router.callback_query(F.data == "cb:settings:lang")
async def cb_settings_lang(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Language"), "", text("Select your language:"), separator="\n")),
            reply_markup=_keyboard([
                [_cb_button("English", "cb:lang:en"), _cb_button("Español", "cb:lang:es")],
                [_cb_button("Français", "cb:lang:fr"), _cb_button("中文", "cb:lang:zh")],
                [_cb_button("⬅️ Back", "cb:settings")],
            ]),
        )


@router.callback_query(F.data == "cb:playlist")
async def cb_playlist(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Playlist Download"), "", text("Send a playlist URL to download all tracks."), separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:history")
async def cb_history(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    jobs = dl_list_jobs(user["telegram_id"])
    lines = [bold("Recent Downloads"), ""]
    if not jobs:
        lines.append(italic("No downloads yet."))
    else:
        for j in jobs[:10]:
            status_icon = "✅" if j.get("status") == "completed" else ("❌" if j.get("status") == "failed" else "⏳")
            lines.append(text(f"{status_icon} ", text(str(j.get('url', ''))[:60]), text(f" — {j.get('status', 'unknown')}")))
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(*lines, separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:favorites")
async def cb_favorites(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    favs = auth_list_favorites(user["telegram_id"])
    lines = [bold(f"Your Favorites ({len(favs)})"), ""]
    if not favs:
        lines.append(italic("No favorites yet."))
    else:
        for f in favs[:20]:
            lines.append(text(f"• {str(f.get('title', 'Unknown'))[:60]}"))
    lines.append("")
    lines.append(text("Use /favorites to see full details."))
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(*lines, separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:quality")
async def cb_quality(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    current = u.get("download_quality", "best")
    quality_map = {"best": "🟢 Best Quality", "high": "🟡 High Quality", "medium": "🟠 Medium Quality", "low": "🔴 Low Quality (audio only)"}
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold("Download Quality"),
                "",
                text("Current: ", text(quality_map.get(current, current))),
                separator="\n",
            )),
            reply_markup=quality_keyboard(current),
        )


@router.callback_query(F.data.startswith("cb:quality:"))
async def cb_quality_select(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    quality = callback.data[len("cb:quality:"):]
    valid = {"best", "high", "medium", "low"}
    if quality not in valid:
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "Invalid quality", show_alert=True)
        return
    u = _get_or_create_user(user["telegram_id"], user["username"], user["first_name"])
    u["download_quality"] = quality
    from auth import update_user
    update_user(u.get("id", ""), download_quality=quality)
    quality_map = {"best": "🟢 Best Quality", "high": "🟡 High Quality", "medium": "🟠 Medium Quality", "low": "🔴 Low Quality (audio only)"}
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, f"Quality set to {quality_map[quality]}")
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold("Download Quality"),
                "",
                text("Current: ", text(quality_map[quality])),
                italic("Quality saved for future downloads."),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:schedule")
async def cb_schedule(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold("Schedule Download"),
                "",
                text("Usage: ", code("/schedule <url> <cron>")),
                text("Example: ", code('/schedule https://youtu.be/xxx "0 2 * * *"')),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:admin")
async def cb_admin(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(bold("Admin Panel"), "", text("Owner-only management:"), separator="\n")),
            reply_markup=admin_keyboard(),
        )


@router.callback_query(F.data == "cb:admin:users")
async def cb_admin_users(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    users = _load_users()
    lines = [bold("All Users"), "", text(f"Total: {len(users)}"), ""]
    for u in users[:50]:
        lines.append(text(f"• {u.get('first_name', 'User')} ({u.get('telegram_id')}) — {u.get('tier', 'free')}"))
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(*lines, separator="\n")),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:admin:allusers")
async def cb_admin_allusers(callback: CallbackQuery) -> None:
    await cb_admin_users(callback)


@router.callback_query(F.data == "cb:admin:stats")
async def cb_admin_stats(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    users = _load_users()
    total_downloads = sum(u.get("download_count", 0) for u in users)
    total_keys = sum(len(u.get("keys", [])) for u in users)
    total_bytes = sum(u.get("monthly_bytes", 0) for u in users)
    gb = total_bytes / (1024 ** 3)
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id)
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            rt_stats(len(users), total_downloads, total_keys, gb),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data == "cb:admin:broadcast")
async def cb_admin_broadcast(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Use /broadcast <message>")


@router.callback_query(F.data == "cb:admin:keys")
async def cb_admin_keys(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Key management via /keys")


@router.callback_query(F.data == "cb:admin:system")
async def cb_admin_system(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    if not _is_admin(user["telegram_id"]):
        bot = await get_bot()
        if not bot:
            return
        await _answer_callback_query(bot, callback.id, "⛔ Owner-only", show_alert=True)
        return
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "System info coming soon")


@router.callback_query(F.data.startswith("cb:dl:"))
async def cb_download_url(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    url = callback.data[len("cb:dl:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Download started")
    await _do_download(user, url, user["chat_id"], bot)


@router.callback_query(F.data.startswith("cb:fav:dl:"))
async def cb_fav_download(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    url = callback.data[len("cb:fav:dl:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, "Download started")
    await _do_download(user, url, user["chat_id"], bot)


@router.callback_query(F.data.startswith("cb:tier:"))
async def cb_tier_select(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    tier = callback.data[len("cb:tier:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, f"Tier set to {tier}")
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold(f"Tier: {tier}"),
                italic("Tier updated."),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


@router.callback_query(F.data.startswith("cb:lang:"))
async def cb_lang_select(callback: CallbackQuery) -> None:
    user = _extract_user_from_callback(callback)
    lang = callback.data[len("cb:lang:"):]
    bot = await get_bot()
    if not bot:
        return
    await _answer_callback_query(bot, callback.id, f"Language set to {lang}")
    msg = callback.message
    if msg:
        await _edit_message(
            bot,
            msg.chat.id,
            msg.message_id,
            str(text(
                bold(f"Language: {lang}"),
                italic("Language updated."),
                separator="\n",
            )),
            reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
        )


# ---------------------------------------------------------------------------
# Inline query
# ---------------------------------------------------------------------------

@router.inline_query()
async def handle_inline_query(inline_query: InlineQuery) -> None:
    query = inline_query.query or ""
    bot = await get_bot()
    if not bot:
        return
    if not query:
        await _answer_inline_query(bot, inline_query.id, [], cache_time=1)
        return
    try:
        results = dl_search(query)
    except Exception as exc:
        logger.error("inline search failed: %s", exc)
        results = []
    from aiogram.types import InlineQueryResultArticle, InputTextMessageContent
    inline_results = []
    for r in results[:10]:
        inline_results.append(
            InlineQueryResultArticle(
                id=str(uuid.uuid4()),
                title=str(r.get("title", "Unknown"))[:100],
                input_message_content=InputTextMessageContent(
                    message_text=f"/download {str(r.get('url', ''))}"
                ),
            )
        )
    await _answer_inline_query(bot, inline_query.id, inline_results, cache_time=300)


# ---------------------------------------------------------------------------
# Pre-checkout query
# ---------------------------------------------------------------------------

@router.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery) -> None:
    bot = await get_bot()
    if not bot:
        return
    await _answer_pre_checkout_query(bot, pre_checkout_query.id, ok=True)


# ---------------------------------------------------------------------------
# Successful payment
# ---------------------------------------------------------------------------

@router.message(F.successful_payment)
async def successful_payment_handler(message: Message) -> None:
    user = _extract_user_from_message(message)
    bot = await get_bot()
    if not bot:
        return
    await _send_message(
        bot,
        user["chat_id"],
        "✅ Payment received! Thank you for supporting Videl-Api.",
        reply_markup=_keyboard([[_cb_button("⬅️ Menu", "cb:menu")]]),
    )


# ---------------------------------------------------------------------------
# Handler registration
# ---------------------------------------------------------------------------

def _register_handlers() -> None:
    dp.include_router(router)
    logger.info("All Telegram bot handlers registered with Router (Rich Text UI)")


_register_handlers()


# ---------------------------------------------------------------------------
# Webhook / polling helpers
# ---------------------------------------------------------------------------

async def set_webhook(base_url: str) -> None:
    bot = await get_bot()
    if not bot:
        return
    try:
        await bot.set_webhook(url=f"{base_url}/webhook/telegram", drop_pending_updates=True)
        logger.info("Webhook set: %s/webhook/telegram", base_url)
    except Exception as exc:
        logger.error("set_webhook failed: %s", exc)


async def delete_webhook() -> None:
    bot = await get_bot()
    if not bot:
        return
    for attempt in range(5):
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            logger.info("Cleared existing webhook before polling")
            return
        except Exception as exc:
            logger.warning("Could not clear webhook (attempt %d/5): %s", attempt + 1, exc)
            await asyncio.sleep(2)


async def set_bot_commands() -> None:
    bot = await get_bot()
    if not bot:
        return
    commands = [
        BotCommand(command="start", description="Welcome & main menu"),
        BotCommand(command="help", description="Show help"),
        BotCommand(command="search", description="Search media"),
        BotCommand(command="download", description="Download media"),
        BotCommand(command="formats", description="List formats"),
        BotCommand(command="info", description="Track info"),
        BotCommand(command="lyrics", description="Search lyrics"),
        BotCommand(command="key", description="Manage API keys"),
        BotCommand(command="key:view", description="View key details"),
        BotCommand(command="createkey", description="Create API key"),
        BotCommand(command="buy", description="Upgrade tier"),
        BotCommand(command="status", description="Bot status"),
        BotCommand(command="sources", description="Supported platforms"),
        BotCommand(command="settings", description="Bot settings"),
        BotCommand(command="playlist", description="Playlist download"),
        BotCommand(command="history", description="Download history"),
        BotCommand(command="notify", description="Notifications"),
        BotCommand(command="feedback", description="Send feedback"),
        BotCommand(command="language", description="Change language"),
        BotCommand(command="admin", description="Admin panel (owner)"),
        BotCommand(command="broadcast", description="Broadcast (owner)"),
        BotCommand(command="users", description="List users (owner)"),
        BotCommand(command="stats", description="Bot statistics (owner)"),
        BotCommand(command="batch", description="Batch download"),
        BotCommand(command="recent", description="Recent downloads"),
        BotCommand(command="platforms", description="Supported platforms"),
        BotCommand(command="favorites", description="Your saved favorites"),
        BotCommand(command="quality", description="Set download quality"),
        BotCommand(command="convert", description="Convert audio format"),
        BotCommand(command="top", description="Trending search"),
        BotCommand(command="ping", description="Check bot latency"),
        BotCommand(command="donate", description="Support the project"),
        BotCommand(command="schedule", description="Schedule download"),
    ]
    try:
        await bot.set_my_commands(commands)
        logger.info("Bot commands set (%d commands)", len(commands))
    except Exception as exc:
        logger.error("set_my_commands failed: %s", exc)


# ---------------------------------------------------------------------------
# Update processing (FastAPI webhook entry point)
# ---------------------------------------------------------------------------

async def process_update(update: dict) -> None:
    bot = await get_bot()
    if not bot:
        return
    try:
        tg_update = Update(**update)
        await dp.feed_update(bot, tg_update)
    except Exception as exc:
        logger.error("process_update failed: %s", exc)


# ---------------------------------------------------------------------------
# Polling (long-polling entry point)
# ---------------------------------------------------------------------------

async def start_bot_polling() -> None:
    """Long-polling entry point using aiogram Dispatcher."""
    global _polling_active

    if _polling_active:
        logger.warning("Telegram polling already active; not starting duplicate loop")
        return

    _polling_active = True
    bot = await get_bot()
    if not bot:
        _polling_active = False
        return

    # Startup delay to let any previous process fully release Telegram's getUpdates
    await asyncio.sleep(5)

    # Clear any existing webhook so polling can work without conflicts
    await delete_webhook()

    logger.info("Telegram bot polling started")
    try:
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=True,
            polling_timeout=30,
        )
    except asyncio.CancelledError:
        logger.info("Telegram bot polling cancelled (shutdown)")
        raise
    except Exception as exc:
        logger.error("Polling error: %s", exc)
        # Indefinite conflict backoff: 5s -> 600s cap
        backoff = 5
        while True:
            logger.warning("Polling crashed, retrying in %ds: %s", backoff, exc)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 600)
            try:
                await dp.start_polling(
                    bot,
                    allowed_updates=dp.resolve_used_update_types(),
                    drop_pending_updates=True,
                    polling_timeout=30,
                )
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc2:
                exc = exc2
                continue
    finally:
        _polling_active = False
        logger.info("Telegram bot polling stopped")
