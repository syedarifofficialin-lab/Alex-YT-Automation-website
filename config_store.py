"""Shared paths, configuration, and generation history for Alex Automations."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
OUTPUTS_DIR = Path(os.getenv("OUTPUTS_DIR", str(BASE_DIR / "outputs")))
TMP_DIR = DATA_DIR / "tmp"

CONFIG_PATH = DATA_DIR / "config.json"
HISTORY_PATH = DATA_DIR / "history.json"
SCHEDULER_LOG_PATH = DATA_DIR / "scheduler_log.json"
CLIENT_SECRET_PATH = DATA_DIR / "client_secret.json"
YOUTUBE_TOKEN_PATH = DATA_DIR / "youtube_token.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "gemini_api_key": "",
    "voice": "en-US-AndrewNeural",
    "default_format": "short",
    "default_short_seconds": 35,
    "default_niche": "moral_fables",
    "youtube_privacy": "public",
    "auto_upload_youtube": True,
    "scheduler_enabled": True,
}

WEEKLY_UPLOAD_SCHEDULE_IST: dict[str, dict[str, Any]] = {
    "mon": {"hour": 17, "minute": 30, "window": "5:00 PM - 6:30 PM IST", "priority": "Medium"},
    "tue": {"hour": 17, "minute": 30, "window": "5:00 PM - 6:30 PM IST", "priority": "Medium"},
    "wed": {"hour": 17, "minute": 0, "window": "4:30 PM - 6:00 PM IST", "priority": "Medium"},
    "thu": {"hour": 17, "minute": 30, "window": "5:00 PM - 7:00 PM IST", "priority": "High"},
    "fri": {"hour": 16, "minute": 30, "window": "4:00 PM - 6:00 PM IST", "priority": "Highest"},
    "sat": {"hour": 9, "minute": 30, "window": "9:00 AM - 11:00 AM IST", "priority": "Highest"},
    "sun": {"hour": 9, "minute": 30, "window": "9:00 AM - 11:00 AM IST", "priority": "High"},
}

def ensure_dirs() -> None:
    """Create required runtime directories and materialize cloud env secrets if provided."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env_secret = os.getenv("YOUTUBE_CLIENT_SECRET_JSON", "").strip()
    if env_secret and not CLIENT_SECRET_PATH.exists():
        CLIENT_SECRET_PATH.write_text(env_secret, encoding="utf-8")
    env_token = os.getenv("YOUTUBE_TOKEN_JSON", "").strip()
    if env_token and not YOUTUBE_TOKEN_PATH.exists():
        YOUTUBE_TOKEN_PATH.write_text(env_token, encoding="utf-8")


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    ensure_dirs()
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def load_config() -> dict[str, Any]:
    """Load persisted configuration merged with defaults and environment overrides."""
    ensure_dirs()
    cfg = dict(DEFAULT_CONFIG)
    stored = _read_json(CONFIG_PATH, {})
    if isinstance(stored, dict):
        cfg.update(stored)
    env_key = os.getenv("GEMINI_API_KEY", "").strip()
    if env_key and not cfg.get("gemini_api_key"):
        cfg["gemini_api_key"] = env_key
    return cfg


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    """Persist allowed configuration updates and return sanitized config."""
    cfg = load_config()
    for key in DEFAULT_CONFIG:
        if key in updates and updates[key] is not None:
            val = updates[key]
            if key == "gemini_api_key" and isinstance(val, str):
                val = val.strip()
                if not val:
                    continue
            cfg[key] = val
    _write_json(CONFIG_PATH, cfg)
    return sanitize_config(cfg)


def sanitize_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a UI-safe configuration dict without exposing the raw API key."""
    raw_key = str(cfg.get("gemini_api_key") or "").strip()
    masked = f"{raw_key[:4]}...{raw_key[-4:]}" if len(raw_key) >= 10 else ("***" if raw_key else "")
    return {
        "has_gemini_key": bool(raw_key),
        "gemini_key_masked": masked,
        "voice": cfg.get("voice", DEFAULT_CONFIG["voice"]),
        "default_format": cfg.get("default_format", DEFAULT_CONFIG["default_format"]),
        "default_short_seconds": int(cfg.get("default_short_seconds", 30)),
        "default_niche": cfg.get("default_niche", DEFAULT_CONFIG["default_niche"]),
        "youtube_privacy": cfg.get("youtube_privacy", "private"),
        "auto_upload_youtube": bool(cfg.get("auto_upload_youtube", True)),
        "scheduler_enabled": bool(cfg.get("scheduler_enabled", True)),
    }


def load_scheduler_logs() -> list[dict[str, Any]]:
    """Load recent 24/7 scheduler execution logs newest-first."""
    ensure_dirs()
    data = _read_json(SCHEDULER_LOG_PATH, [])
    return data if isinstance(data, list) else []


def append_scheduler_log(entry: dict[str, Any]) -> None:
    """Prepend a scheduler execution log entry (capped at 50 entries)."""
    logs = load_scheduler_logs()
    logs.insert(0, entry)
    _write_json(SCHEDULER_LOG_PATH, logs[:50])


def load_history() -> list[dict[str, Any]]:
    """Load generated video history newest-first."""
    ensure_dirs()
    data = _read_json(HISTORY_PATH, [])
    return data if isinstance(data, list) else []


def save_history_item(item: dict[str, Any]) -> None:
    """Prepend or update a generated video item in history."""
    items = load_history()
    item_id = item.get("id")
    updated = False
    for idx, existing in enumerate(items):
        if existing.get("id") == item_id:
            items[idx] = item
            updated = True
            break
    if not updated:
        items.insert(0, item)
    _write_json(HISTORY_PATH, items[:200])


def update_history_item(item_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    """Update fields on an existing history record by id."""
    items = load_history()
    for idx, existing in enumerate(items):
        if existing.get("id") == item_id:
            existing.update(patch)
            items[idx] = existing
            _write_json(HISTORY_PATH, items[:200])
            return existing
    return None
