"""
core/settings_manager.py — Manages config/settings.json for C.H.I.N.N.U OS.
Never modifies .env or config/api_keys.json.
"""
from __future__ import annotations

import copy
import json
import sys
import threading
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
SETTINGS_FILE = BASE_DIR / "config" / "settings.json"
_lock = threading.Lock()

DEFAULT_SETTINGS: dict = {
    "user_name": "",
    "city": "Hyderabad",
    "startup": {
        "fullscreen_on_startup": True,
        "wait_internet_seconds": 20,
        "companion_mode_enabled": True,
        "companion_idle_seconds": 60,
    },
    "greeting": {
        "enabled": True,
        "min_away_minutes": 30,
    },
    "wake_word": {
        "enabled": True,
        "engine": "auto",  # auto | porcupine | openwakeword | whisper
        "silence_sleep_seconds": 20,
        "sensitivity": 0.55,
        "pre_roll_seconds": 3.0,
        "mic_hotkey": "Ctrl+Shift+M",
    },
    "proactive": {
        "enabled": True,
        "quiet_hours_start": "23:00",
        "quiet_hours_end": "07:00",
        "cooldown_minutes": 20,
        "morning_briefing": True,
        "reminders": True,
        "wellbeing_nudges": True,
        "break_minutes": 90,
        "water_minutes": 60,
        "low_battery_pct": 20,
        "mood_memory": True,
        "evening_summary": True,
        "evening_hour": 21,
    },
}


def _deep_merge(defaults: dict, current: dict) -> dict:
    out = copy.deepcopy(defaults)
    for k, v in (current or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict:
    with _lock:
        if not SETTINGS_FILE.exists():
            return copy.deepcopy(DEFAULT_SETTINGS)
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return _deep_merge(DEFAULT_SETTINGS, raw)
        except Exception:
            pass
        return copy.deepcopy(DEFAULT_SETTINGS)


def save_settings(settings: dict) -> dict:
    merged = _deep_merge(DEFAULT_SETTINGS, settings)
    with _lock:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    return merged


def update_settings(patch: dict) -> dict:
    cur = load_settings()
    merged = _deep_merge(cur, patch)
    return save_settings(merged)


def get_effective_user_name() -> str:
    cfg = load_settings()
    name = (cfg.get("user_name") or "").strip()
    if name:
        return name
    try:
        from memory.config_manager import get_user_name
        return (get_user_name() or "").strip()
    except Exception:
        return ""
