"""
actions/routines.py — One-word Voice Routines / Modes ("Coding Mode",
"Movie Mode", "Study Mode", "Focus Mode") plus user-saved custom routines.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


ROUTINES_FILE = _base_dir() / "memory" / "routines.json"

_BUILTIN_ROUTINES: dict[str, dict] = {
    "coding": {
        "description": "Opens VS Code and Terminal, enables dark mode, sets volume to 35%.",
        "apps": ["vscode", "terminal"],
        "settings": [("dark_mode_on", None), ("volume_set", 35)],
    },
    "movie": {
        "description": "Opens YouTube, sets volume to 80%, brightness to 85%.",
        "apps": ["youtube"],
        "settings": [("volume_set", 80)],
    },
    "study": {
        "description": "Opens Google, sets volume to 25% for quiet focus.",
        "apps": ["google"],
        "settings": [("volume_set", 25)],
    },
    "focus": {
        "description": "Mutes system audio and opens Spotify for deep work.",
        "apps": ["spotify"],
        "settings": [("mute", None)],
    },
    "morning": {
        "description": "Opens Gmail and Google for your morning check-in.",
        "apps": ["gmail", "google"],
        "settings": [("volume_set", 50)],
    },
}


def _load_custom() -> dict[str, dict]:
    if not ROUTINES_FILE.exists():
        return {}
    try:
        data = json.loads(ROUTINES_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_custom(data: dict[str, dict]) -> None:
    ROUTINES_FILE.parent.mkdir(parents=True, exist_ok=True)
    ROUTINES_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _run_routine(name: str, player=None) -> str:
    key = (name or "").strip().lower().removesuffix(" mode").strip()
    custom = _load_custom()
    spec = custom.get(key) or _BUILTIN_ROUTINES.get(key)
    if not spec:
        avail = sorted(set(_BUILTIN_ROUTINES) | set(custom))
        return f"Routine '{name}' not found. Available modes: {', '.join(avail)}."

    from actions.open_app import open_app
    from actions.computer_settings import computer_settings

    done_apps = []
    for app in spec.get("apps", []):
        try:
            open_app({"app_name": app}, player=player)
            done_apps.append(app)
        except Exception:
            pass

    for act, val in spec.get("settings", []):
        try:
            p = {"action": act}
            if val is not None:
                p["value"] = str(val)
            computer_settings(p, player=player)
        except Exception:
            pass

    summary = f"Activated '{key}' mode ({', '.join(done_apps) or 'settings applied'})."
    if player:
        player.write_log(f"SYS: {summary}")
    return summary


def routines_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "run").strip().lower()
    name = (params.get("name") or "").strip()

    if action == "list":
        custom = _load_custom()
        lines = ["Built-in modes:"]
        for k, v in _BUILTIN_ROUTINES.items():
            lines.append(f"• {k}: {v['description']}")
        if custom:
            lines.append("\nCustom modes:")
            for k, v in custom.items():
                lines.append(f"• {k}: apps={', '.join(v.get('apps', []))}")
        res = "\n".join(lines)
        if player:
            player.show_content("VOICE ROUTINES", res)
        return res

    if action == "create":
        key = name.lower().removesuffix(" mode").strip()
        if not key:
            return "Please give a name for the custom routine."
        apps_raw = params.get("apps") or []
        if isinstance(apps_raw, str):
            apps = [a.strip() for a in apps_raw.split(",") if a.strip()]
        else:
            apps = [str(a).strip() for a in apps_raw if str(a).strip()]
        if not apps:
            return "Please list at least one app or website for this routine."
        custom = _load_custom()
        custom[key] = {
            "description": f"Custom routine opening {', '.join(apps)}",
            "apps": apps,
            "settings": [],
        }
        _save_custom(custom)
        return f"Saved custom routine '{key}' ({', '.join(apps)})."

    if action == "delete":
        key = name.lower().removesuffix(" mode").strip()
        custom = _load_custom()
        if key not in custom:
            return f"No custom routine named '{name}' found."
        del custom[key]
        _save_custom(custom)
        return f"Deleted custom routine '{key}'."

    # default: run
    if not name:
        return "Which mode should I activate? Available: coding, movie, study, focus, morning."
    return _run_routine(name, player=player)


TOOL = {
    "name": "voice_routines",
    "description": (
        "Run, list, create, or delete one-word multi-step Voice Routines / Modes "
        "(e.g. 'coding', 'movie', 'study', 'focus', 'morning')."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: run, list, create, delete"
            },
            "name": {
                "type": "STRING",
                "description": "Routine name such as coding, movie, study, focus, morning"
            },
            "apps": {
                "type": "STRING",
                "description": "Comma-separated apps for action='create' (e.g. 'vscode, spotify')"
            }
        },
        "required": ["action"]
    },
    "handler": routines_action,
}
