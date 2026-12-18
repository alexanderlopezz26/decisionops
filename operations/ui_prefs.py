"""Persistent local & per-user UI preferences (language and theme) shared with the desktop launcher.

Stored in <DECISIONOPS_DATA_DIR>/config/ui-preferences.json so that:
- The Windows tray launcher, native dialogs, and offline/503 recovery screens always know the
  active language and theme even when PostgreSQL is unavailable.
- Authenticated users each keep their own independent language and theme preference without
  requiring database migrations.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .runtime_paths import get_data_dir

VALID_LANGUAGES = {"en", "es"}
VALID_THEMES_DISK = {"system", "light", "dark"}


def normalize_language(value: str | None) -> str:
    return "es" if str(value or "").strip().lower() == "es" else "en"


def normalize_theme_disk(value: str | None) -> str:
    v = str(value or "").strip().lower()
    if v in {"light", "dark"}:
        return v
    return "system"


def disk_theme_to_web(value: str | None) -> str:
    v = normalize_theme_disk(value)
    return "auto" if v == "system" else v


def _prefs_path() -> Path:
    return get_data_dir() / "config" / "ui-preferences.json"


def _read_raw(path: Path) -> dict:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def has_saved_preferences() -> bool:
    return _prefs_path().is_file()


def get_ui_preferences(username: str = "") -> dict[str, str | bool]:
    path = _prefs_path()
    raw = _read_raw(path)
    exists = bool(raw)
    lang = normalize_language(raw.get("language"))
    theme_disk = normalize_theme_disk(raw.get("theme"))

    uname = str(username or "").strip()
    if uname:
        users = raw.get("users")
        if isinstance(users, dict) and isinstance(users.get(uname), dict):
            user_pref = users[uname]
            if user_pref.get("language"):
                lang = normalize_language(user_pref.get("language"))
            if user_pref.get("theme"):
                theme_disk = normalize_theme_disk(user_pref.get("theme"))

    return {
        "language": lang,
        "theme": disk_theme_to_web(theme_disk),
        "theme_disk": theme_disk,
        "persisted": exists,
    }


def save_ui_preferences(
    *,
    language: str | None = None,
    theme: str | None = None,
    username: str = "",
) -> dict[str, str | bool]:
    path = _prefs_path()
    raw = _read_raw(path)
    if not isinstance(raw.get("users"), dict):
        raw["users"] = {}

    cur_lang = normalize_language(raw.get("language"))
    cur_theme = normalize_theme_disk(raw.get("theme"))

    new_lang = normalize_language(language) if language is not None else cur_lang
    new_theme = normalize_theme_disk(theme) if theme is not None else cur_theme

    # Always update top-level local preference so the Windows launcher, tray menu,
    # and offline/503 recovery screens immediately match the active session.
    raw["language"] = new_lang
    raw["theme"] = new_theme

    uname = str(username or "").strip()
    if uname:
        user_entry = raw["users"].get(uname)
        if not isinstance(user_entry, dict):
            user_entry = {}
        user_entry["language"] = new_lang if language is not None else normalize_language(user_entry.get("language") or new_lang)
        user_entry["theme"] = new_theme if theme is not None else normalize_theme_disk(user_entry.get("theme") or new_theme)
        raw["users"][uname] = user_entry

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass

    return get_ui_preferences(username=uname)


def resolve_request_language(request) -> str:
    """Resolve active language for a Django request without failing when PostgreSQL is down."""
    username = ""
    try:
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            username = user.get_username()
    except Exception:
        username = ""

    prefs = get_ui_preferences(username=username)
    if username:
        return str(prefs["language"])
    cookie_lang = (request.COOKIES.get("decisionops_lang") or "").strip().lower()
    if cookie_lang in VALID_LANGUAGES:
        return cookie_lang
    if prefs["persisted"]:
        return str(prefs["language"])
    accept = (request.META.get("HTTP_ACCEPT_LANGUAGE") or "").lower()
    if accept.startswith("es"):
        return "es"
    return "en"


def ui_preferences_context(request) -> dict[str, str]:
    """Template context processor safe even during DB outages (503) or 500 errors."""
    username = ""
    try:
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            username = user.get_username()
    except Exception:
        username = ""

    prefs = get_ui_preferences(username=username)
    lang = str(prefs["language"])
    if not username:
        cookie_lang = (request.COOKIES.get("decisionops_lang") or "").strip().lower()
        if cookie_lang in VALID_LANGUAGES:
            lang = cookie_lang

    return {
        "ui_lang": lang,
        "ui_theme": str(prefs["theme"]),
        "ui_prefs_persisted": "1" if prefs["persisted"] else "0",
        "ui_username": username,
    }
