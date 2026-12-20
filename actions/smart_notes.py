"""
actions/smart_notes.py — Quick notes, to-dos, and live countdown timers.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


NOTES_FILE = _base_dir() / "memory" / "notes.json"
_lock = threading.Lock()


def _load_notes() -> list[dict]:
    if not NOTES_FILE.exists():
        return []
    try:
        data = json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_notes(items: list[dict]) -> None:
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    NOTES_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def _start_timer(seconds: int, label: str, player=None) -> str:
    seconds = max(1, min(int(seconds), 86400))
    label = (label or "Timer").strip()

    def _worker():
        time.sleep(seconds)
        msg = f"⏰ Timer finished: {label}"
        print(f"[SmartNotes] {msg}")
        if player:
            try:
                player.write_log(f"SYS: {msg}")
                if getattr(player, "request_say", None):
                    player.request_say(
                        f"Tell the user naturally in their language that their '{label}' timer is up!"
                    )
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    mins, secs = divmod(seconds, 60)
    dur_str = f"{mins}m {secs}s" if mins else f"{secs}s"
    return f"Timer set for {dur_str} ({label})."


def smart_notes_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "list").strip().lower()
    text = (params.get("text") or "").strip()

    if action == "timer":
        mins = params.get("minutes") or 0
        secs = params.get("seconds") or 0
        try:
            total = int(float(mins) * 60 + float(secs))
        except (TypeError, ValueError):
            total = 0
        if total <= 0:
            return "Please specify a positive timer duration in minutes or seconds."
        res = _start_timer(total, text or "Countdown", player=player)
        if player:
            player.write_log(f"SYS: {res}")
        return res

    with _lock:
        notes = _load_notes()

        if action == "add":
            if not text:
                return "Please specify the note text to save."
            entry = {
                "id": int(time.time() * 1000) % 1000000,
                "text": text,
                "done": False,
                "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            notes.append(entry)
            _save_notes(notes)
            if player:
                player.write_log(f"SYS: Saved note — {text}")
            return f"Saved note: {text}"

        if action in ("done", "complete"):
            if not text:
                return "Tell me which note to mark as done."
            tl = text.lower()
            for item in notes:
                if tl in item.get("text", "").lower() and not item.get("done"):
                    item["done"] = True
                    _save_notes(notes)
                    return f"Marked done: {item['text']}"
            return f"No pending note matched '{text}'."

        if action in ("delete", "remove", "clear"):
            if text.lower() == "all":
                _save_notes([])
                return "Cleared all saved notes."
            tl = text.lower()
            kept = [n for n in notes if tl not in n.get("text", "").lower()]
            if len(kept) == len(notes):
                return f"No note matched '{text}'."
            _save_notes(kept)
            return f"Deleted note matching '{text}'."

        # default: list
        if not notes:
            return "You have no saved notes or to-dos right now."
        pending = [n for n in notes if not n.get("done")]
        done = [n for n in notes if n.get("done")]
        lines = [f"• {n['text']}" for n in pending]
        if done:
            lines.append(f"({len(done)} completed)")
        summary = "Your notes:\n" + ("\n".join(lines) if lines else "All done!")
        if player:
            player.show_content("NOTES & TO-DOS", summary)
        return summary


TOOL = {
    "name": "smart_notes",
    "description": "Manage personal notes and to-dos (add, list, complete, delete) or set a live countdown timer (action='timer').",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: add, list, complete, delete, timer"
            },
            "text": {
                "type": "STRING",
                "description": "Note content, search match to complete/delete, or timer label"
            },
            "minutes": {
                "type": "NUMBER",
                "description": "Timer duration in minutes (used when action='timer')"
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Timer duration in seconds (used when action='timer')"
            }
        },
        "required": ["action"]
    },
    "handler": smart_notes_action,
}
