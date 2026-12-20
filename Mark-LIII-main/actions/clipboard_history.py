"""
actions/clipboard_history.py — Remembers recent copied text/links (up to 20 items)
and lets Chinnu read, copy back, open links, or clear clipboard history.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


HISTORY_FILE = _base_dir() / "memory" / "clipboard_history.json"
_MAX_ITEMS = 20
_lock = threading.Lock()
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def _load() -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(items[:_MAX_ITEMS], indent=2, ensure_ascii=False), encoding="utf-8")


def record_clip(text: str) -> None:
    """Record a clipboard entry cleanly (safe to call from Qt signal)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return
    # Avoid hoarding giant megabyte blobs
    if len(cleaned) > 10000:
        cleaned = cleaned[:10000]
    with _lock:
        items = [it for it in _load() if it.get("text") != cleaned]
        items.insert(0, {
            "text": cleaned,
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        _save(items)


def clipboard_history_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "latest").strip().lower()
    idx_raw = params.get("index")

    with _lock:
        items = _load()

    # Fallback: read current live clipboard if history is empty
    if not items:
        try:
            import pyperclip
            cur = (pyperclip.paste() or "").strip()
            if cur:
                record_clip(cur)
                with _lock:
                    items = _load()
        except Exception:
            pass

    if action == "clear":
        with _lock:
            _save([])
        return "Cleared clipboard history."

    if not items:
        return "Clipboard history is empty right now."

    if action == "list":
        lines = []
        for i, it in enumerate(items[:10], start=1):
            preview = it["text"].replace("\n", " ")[:90]
            lines.append(f"{i}. [{it.get('ts', '')}] {preview}")
        res = "Recent clipboard items:\n" + "\n".join(lines)
        if player:
            player.show_content("CLIPBOARD HISTORY", res)
        return res

    if action == "copy":
        try:
            i = max(1, int(idx_raw or 1)) - 1
        except (TypeError, ValueError):
            i = 0
        if i >= len(items):
            return f"Only {len(items)} item(s) in clipboard history."
        chosen = items[i]["text"]
        try:
            import pyperclip
            pyperclip.copy(chosen)
            return f"Copied item #{i + 1} back to clipboard: {chosen[:80]}"
        except Exception as e:
            return f"Could not copy item: {e}"

    if action in ("open_link", "open_url"):
        for it in items:
            m = _URL_RE.search(it.get("text", ""))
            if m:
                url = m.group(0).rstrip(".,);]")
                try:
                    if sys.platform == "win32":
                        os.startfile(url)
                    else:
                        import webbrowser
                        webbrowser.open(url)
                    return f"Opened copied link: {url}"
                except Exception as e:
                    return f"Failed to open link: {e}"
        return "No URL found in recent clipboard items."

    # default: latest
    latest_text = items[0]["text"]
    if player:
        player.show_content("LATEST CLIPBOARD", latest_text)
    return f"Latest clipboard item ({items[0].get('ts', '')}):\n{latest_text[:1500]}"


TOOL = {
    "name": "clipboard_history",
    "description": (
        "Read recent copied clipboard items, restore an item back to clipboard, "
        "open the most recently copied URL, or clear clipboard history."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: latest, list, copy, open_link, clear"
            },
            "index": {
                "type": "INTEGER",
                "description": "1-based index for action='copy' (1 = most recent)"
            }
        },
        "required": ["action"]
    },
    "handler": clipboard_history_action,
}
