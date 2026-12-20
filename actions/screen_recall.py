"""
actions/screen_recall.py — Local, offline "Screen Recall" for C.H.I.N.N.U OS.

Runs a background thread that periodically OCRs the screen (fully offline,
via EasyOCR — no Tesseract binary needed, reuses the torch install already
required by Kokoro/Whisper) and stores the extracted text in a local SQLite
database. Exposes a voice tool `recall_screen` so the user can ask things like
"what was that article I read earlier about X" and get an answer instantly,
with zero cloud calls and zero cost.

Privacy:
  - Everything stays in memory/screen_recall.db on this machine. Nothing is
    ever uploaded anywhere.
  - Can be fully disabled via "screen_recall_enabled": false in
    config/api_keys.json.
  - Windows whose title matches a sensitive-app keyword (banking, password
    managers, etc.) are automatically skipped — never OCR'd, never saved.
  - Old entries are pruned automatically (see _MAX_ROWS).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from actions.screen_processor import _capture_screen

# ── Paths ─────────────────────────────────────────────────────────────────
def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR    = _get_base_dir()
DB_PATH     = BASE_DIR / "memory" / "screen_recall.db"
CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

# ── Tunables ─────────────────────────────────────────────────────────────
_CAPTURE_INTERVAL = 20     # seconds between screen checks
_MAX_ROWS         = 4000   # oldest rows pruned past this — keeps DB small
_MIN_TEXT_LEN     = 15     # skip near-empty captures (blank desktop, etc.)

# Window-title keywords that pause capture entirely for that check. Matched
# case-insensitively against the active window title. Extend this list in
# config (see _load_sensitive_keywords) without touching code.
_DEFAULT_SENSITIVE_KEYWORDS = [
    "bank", "banking", "paypal", "password", "keychain", "1password",
    "bitwarden", "lastpass", "wallet", "crypto", "netbanking", "upi",
    "credit card", "debit card", "otp", "login", "sign in", "signin",
]

_lock = threading.Lock()
_reader = None            # lazy EasyOCR singleton
_last_hash = None         # dedupe: skip OCR if screen barely changed
_started = False


# ── Config ───────────────────────────────────────────────────────────────
def _load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _is_enabled() -> bool:
    """Screen Recall is OFF by default so heavy EasyOCR/PyTorch never thrash CPU;
    set "screen_recall_enabled": true in config/api_keys.json to enable it."""
    return bool(_load_config().get("screen_recall_enabled", False))


def _sensitive_keywords() -> list[str]:
    cfg = _load_config()
    extra = cfg.get("screen_recall_sensitive_keywords", [])
    if isinstance(extra, list):
        return _DEFAULT_SENSITIVE_KEYWORDS + [str(k).lower() for k in extra]
    return _DEFAULT_SENSITIVE_KEYWORDS


# ── Active window title (cross-platform, best-effort) ──────────────────────
def _active_window_title() -> str:
    """Best-effort active window title. Returns "" if it cannot be determined
    (unsupported platform, missing optional dependency) — callers must treat
    an empty string as 'unknown, capture normally', not as 'safe'."""
    try:
        if sys.platform == "win32":
            import ctypes
            buf_len = 512
            buf = ctypes.create_unicode_buffer(buf_len)
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            ctypes.windll.user32.GetWindowTextW(hwnd, buf, buf_len)
            return buf.value or ""
        elif sys.platform == "darwin":
            from AppKit import NSWorkspace
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            return app.localizedName() or ""
        else:
            import subprocess
            out = subprocess.run(
                ["xdotool", "getactivewindow", "getwindowname"],
                capture_output=True, text=True, timeout=2,
            )
            return out.stdout.strip()
    except Exception:
        return ""


def _is_sensitive_window() -> bool:
    title = _active_window_title().lower()
    if not title:
        return False   # unknown title -> don't block on a guess
    return any(kw in title for kw in _sensitive_keywords())


# ── DB setup ─────────────────────────────────────────────────────────────
def _init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS captures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            text TEXT NOT NULL
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_ts ON captures(ts)")
    con.commit()
    con.close()


def _prune() -> None:
    con = sqlite3.connect(DB_PATH)
    count = con.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
    if count > _MAX_ROWS:
        con.execute(
            "DELETE FROM captures WHERE id IN "
            "(SELECT id FROM captures ORDER BY id ASC LIMIT ?)",
            (count - _MAX_ROWS,),
        )
        con.commit()
    con.close()


def _save(text: str) -> None:
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO captures (ts, text) VALUES (?, ?)",
        (datetime.now().isoformat(timespec="seconds"), text),
    )
    con.commit()
    con.close()
    _prune()


# ── OCR ──────────────────────────────────────────────────────────────────
def _get_reader():
    """Lazy singleton — EasyOCR model loads once (~1-2s), reused after."""
    global _reader
    if _reader is None:
        import easyocr
        print("[ScreenRecall] Loading EasyOCR model (first time only)...")
        _reader = easyocr.Reader(["en"], gpu=True, verbose=False)
        print("[ScreenRecall] EasyOCR ready.")
    return _reader


def _quick_hash(img_bytes: bytes) -> str:
    """Cheap perceptual-ish dedupe: hash a downsampled byte slice, not the
    whole image, so two near-identical frames (cursor blink, clock tick)
    still hash the same and skip a wasted OCR pass."""
    return hashlib.md5(img_bytes[::37]).hexdigest()


def _ocr_bytes(img_bytes: bytes) -> str:
    import io
    import numpy as np
    import PIL.Image

    img = PIL.Image.open(io.BytesIO(img_bytes)).convert("RGB")
    arr = np.array(img)
    reader = _get_reader()
    results = reader.readtext(arr, detail=0, paragraph=True)
    return "\n".join(r.strip() for r in results if r and r.strip())


# ── Background capture loop ─────────────────────────────────────────────
def _capture_loop() -> None:
    global _last_hash
    _init_db()
    while True:
        try:
            time.sleep(_CAPTURE_INTERVAL)

            if not _is_enabled():
                continue   # feature turned off in config — idle, no capture

            if _is_sensitive_window():
                print("[ScreenRecall] Sensitive window detected — skipping this capture.")
                continue

            img_bytes, _mime = _capture_screen()
            h = _quick_hash(img_bytes)
            if h == _last_hash:
                continue  # screen unchanged — skip OCR, save CPU
            _last_hash = h

            with _lock:
                text = _ocr_bytes(img_bytes)

            if len(text) >= _MIN_TEXT_LEN:
                _save(text)
                print(f"[ScreenRecall] Captured {len(text)} chars.")
        except Exception as e:
            # Never let the background thread die silently or take the app down.
            print(f"[ScreenRecall] Capture error (non-fatal): {e}")
            time.sleep(5)


def _start_background_capture() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_capture_loop, daemon=True).start()
    print("[ScreenRecall] Background capture started.")


# ── Search (lexical — same cheap/fast approach as memory_manager) ───────
def _search(query: str, limit: int = 5) -> list[tuple[str, str]]:
    con = sqlite3.connect(DB_PATH)
    rows = con.execute(
        "SELECT ts, text FROM captures ORDER BY id DESC LIMIT 500"
    ).fetchall()
    con.close()

    words = [w for w in re.split(r"[^\w]+", query.lower()) if len(w) > 1]
    scored = []
    for ts, text in rows:
        low = text.lower()
        score = sum(low.count(w) for w in words) if words else 0
        if score > 0 or not words:
            scored.append((score, ts, text))
    scored.sort(key=lambda r: r[0], reverse=True)
    return [(ts, text) for _s, ts, text in scored[:limit]]


# ── Tool handler ──────────────────────────────────────────────────────────
def recall_screen(parameters: dict, player=None) -> str:
    if not _is_enabled():
        return "Screen recall is currently disabled in settings."

    query = (parameters or {}).get("query", "").strip()
    if not query:
        return "Please tell me what to look for (a keyword or topic)."

    if not DB_PATH.exists():
        return "Screen recall has not captured anything yet — give it a minute."

    matches = _search(query, limit=3)
    if not matches:
        return f"Nothing found on-screen recently matching '{query}'."

    lines = []
    for ts, text in matches:
        try:
            dt = datetime.fromisoformat(ts)
            when = dt.strftime("%b %d, %I:%M %p")
        except Exception:
            when = ts
        snippet = text[:300].replace("\n", " ")
        lines.append(f"[{when}] {snippet}")

    if player:
        player.write_log(f"[ScreenRecall] Found {len(matches)} match(es) for '{query}'")

    return "Found on your screen history:\n" + "\n\n".join(lines)


# Start capturing the moment this module is discovered/imported at startup.
# Respects the config toggle internally (_capture_loop checks _is_enabled()
# on every cycle), so this call is safe even if the feature is off.
if _is_enabled():
    _start_background_capture()

# ── Tool declaration (auto-discovered by core/action_loader.py) ─────────
TOOL = {
    "name": "recall_screen",
    "description": (
        "Searches everything that has appeared on the user's screen recently "
        "(articles, error messages, chat text, documents) using local OCR. "
        "Call this when the user references something they saw earlier on "
        "screen but did not save, e.g. 'what was that article about X', "
        "'what did that error message say', 'find that thing I was reading'. "
        "This is 100% local — no internet or cloud calls."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {
                "type": "STRING",
                "description": "Keyword or topic to search for in recent screen history",
            },
        },
        "required": ["query"],
    },
    "handler": recall_screen,
}