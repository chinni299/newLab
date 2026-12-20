"""
core/proactive.py — Background proactive scheduler for C.H.I.N.N.U OS.

Features (all individually toggleable in config/settings.json["proactive"]):
  1. Morning briefing (after first boot greeting): weather, Telugu Panchangam,
     today's reminders & notes in a short spoken summary with a happy face.
  2. Spoken reminders (supports "10 nimishalu tarvata gurthu chey"), repeats once
     if unacknowledged.
  3. Wellbeing nudges: break reminder after 90 min continuous PC activity, water
     reminder, battery <20% unplugged, post-midnight "late ayyindi padukondi".
  4. Mood memory: local-only mood log in memory/mood_memory.json; gently checks
     in the next day if user sounded sad/stressed; wiped by "forget everything".
  5. Evening summary: tools used today, notes made, study time recap.

Guards:
  - Respects quiet hours (default 23:00-07:00).
  - Never interrupts while user/Chinnu is speaking, in a call, or watching
    fullscreen video — queues messages until free.
  - Enforces max 1 unprompted proactive message per cooldown window (default 20 min).
  - Every proactive message sets a fitting emotion and appends to memory/audit.log.
"""
from __future__ import annotations

import collections
import ctypes
import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from core.settings_manager import BASE_DIR, get_effective_user_name, load_settings

PROACTIVE_STATE_FILE = BASE_DIR / "memory" / "proactive_state.json"
REMINDERS_FILE = BASE_DIR / "memory" / "proactive_reminders.json"
MOOD_MEMORY_FILE = BASE_DIR / "memory" / "mood_memory.json"
AUDIT_LOG_FILE = BASE_DIR / "memory" / "audit.log"

_CALL_KEYWORDS = (
    "zoom", "microsoft teams", "teams", "google meet", "meet -",
    "discord", "skype", "webex", "whatsapp", "facetime", "call",
)

_FULLSCREEN_MEDIA_HINTS = (
    "youtube", "netflix", "prime video", "hotstar", "jiohotstar",
    "vlc", "mpv", "media player", "potplayer", "plex", "twitch",
)

_TELUGU_REL_RE = re.compile(
    r"(?:(\d+(?:\.\d+)?)\s*(nimishalu|nimisham|nimishala|min|mins|minute|minutes|gantalu|ganta|hour|hours|hrs|hr|seconds|sec|secs)\s*(?:tarvata|taruvata|tharuwatha|later)?|"
    r"(?:in|after)\s+(\d+(?:\.\d+)?)\s*(nimishalu|nimisham|min|mins|minute|minutes|hour|hours|hrs|hr|seconds|sec|secs))",
    re.IGNORECASE,
)


@dataclass
class ProactiveMessage:
    kind: str               # briefing | reminder | wellbeing | mood_followup | evening
    text: str
    emotion: str = "happy"
    prompted: bool = False  # explicitly scheduled reminder vs unprompted nudge
    reminder_id: str = ""
    created_ts: float = field(default_factory=time.time)


def _load_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def append_audit_log(event: str, detail: str = "") -> None:
    try:
        AUDIT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().isoformat(timespec="seconds")
        line = f"[{ts}] {event}" + (f" — {detail}" if detail else "") + "\n"
        with open(AUDIT_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _parse_hhmm(hhmm: str, default_min: int) -> int:
    try:
        parts = (hhmm or "").strip().split(":")
        return (int(parts[0]) % 24) * 60 + (int(parts[1]) % 60)
    except Exception:
        return default_min


def in_quiet_hours(now: datetime | None = None, start_hhmm: str = "23:00", end_hhmm: str = "07:00") -> bool:
    now = now or datetime.now()
    cur = now.hour * 60 + now.minute
    start = _parse_hhmm(start_hhmm, 23 * 60)
    end = _parse_hhmm(end_hhmm, 7 * 60)
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    # Overnight window e.g. 23:00 -> 07:00
    return cur >= start or cur < end


def get_windows_idle_seconds() -> float:
    if sys.platform != "win32":
        return 0.0
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            return max(0.0, (tick - lii.dwTime) / 1000.0)
    except Exception:
        pass
    return 0.0


def is_user_busy_or_fullscreen() -> tuple[bool, str]:
    """Detect fullscreen video/apps or active voice/video call windows on Windows."""
    if sys.platform != "win32":
        return False, ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False, ""

        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = (buf.value or "").strip()
        low_title = title.lower()

        if any(k in low_title for k in ("meeting", "zoom meeting", "google meet", "microsoft teams", "voice call", "video call", "huddle")):
            return True, f"in call ({title[:40]})"

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        scr_w = user32.GetSystemMetrics(0)
        scr_h = user32.GetSystemMetrics(1)
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        # Exclude Chinnu's own HUD window from blocking itself
        is_self = "c.h.i.n.n.u" in low_title or "chinnu" in low_title
        if not is_self and scr_w > 0 and scr_h > 0:
            covers_screen = (rect.left <= 2 and rect.top <= 2 and w >= scr_w - 4 and h >= scr_h - 4)
            if covers_screen:
                if any(m in low_title for m in _FULLSCREEN_MEDIA_HINTS) or any(c in low_title for c in _CALL_KEYWORDS) or low_title:
                    return True, f"fullscreen ({title[:40]})"
    except Exception:
        pass
    return False, ""


def parse_relative_reminder(text: str) -> tuple[float, str] | None:
    """
    Parse Telugu/Tenglish/English relative reminder phrases like:
      "10 nimishalu tarvata meeting ani gurthu chey"
      "in 15 minutes remind me to drink water"
    Returns (delay_seconds, cleaned_message) or None.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    m = _TELUGU_REL_RE.search(raw)
    if not m:
        return None

    num_str = m.group(1) or m.group(3)
    unit = (m.group(2) or m.group(4) or "min").lower()
    try:
        val = float(num_str)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None

    if unit.startswith(("hour", "hr", "gant")):
        secs = val * 3600.0
    elif unit.startswith("sec"):
        secs = val
    else:
        secs = val * 60.0

    # Strip boilerplate command words around the phrase to isolate message
    cleaned = _TELUGU_REL_RE.sub("", raw).strip()
    cleaned = re.sub(
        r"\b(remind me to|remind me|set a reminder(?: for)?|gurthu chey|gurtu chey|"
        r"gurthuchey|gurthu cheyyi|ani|cheppu|tarvata|taruvata|after|in|please|chinnu)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.!?:-")
    if not cleaned:
        cleaned = "మీరు చెప్పిన reminder సమయం అయింది!"
    return secs, cleaned


def add_proactive_reminder(message: str, trigger_ts: float, emotion: str = "surprised") -> dict:
    """Persist a reminder for spoken delivery + 1x repeat if unacknowledged."""
    items = _load_json(REMINDERS_FILE, [])
    if not isinstance(items, list):
        items = []
    entry = {
        "id": f"rem_{int(time.time() * 1000)}",
        "message": message.strip(),
        "trigger_ts": float(trigger_ts),
        "emotion": emotion,
        "spoken_once": False,
        "spoken_ts": 0.0,
        "repeated": False,
        "acknowledged": False,
    }
    items.append(entry)
    _save_json(REMINDERS_FILE, items)
    append_audit_log("reminder_added", f"{message[:60]} @ {datetime.fromtimestamp(trigger_ts).strftime('%H:%M')}")
    return entry


def acknowledge_active_reminders() -> int:
    """Mark recently spoken reminders as acknowledged when the user speaks/responds."""
    items = _load_json(REMINDERS_FILE, [])
    if not isinstance(items, list):
        return 0
    changed = 0
    now = time.time()
    for it in items:
        if it.get("spoken_once") and not it.get("acknowledged") and (now - float(it.get("spoken_ts", 0))) < 300:
            it["acknowledged"] = True
            changed += 1
    if changed:
        _save_json(REMINDERS_FILE, items)
    return changed


def record_mood_observation(user_text: str, emotion: str = "neutral") -> None:
    """Analyze user mood lightly and save a local daily summary in memory/mood_memory.json."""
    cfg = load_settings().get("proactive", {})
    if not cfg.get("mood_memory", True):
        return
    txt = (user_text or "").strip().lower()
    if not txt:
        return

    mood = ""
    if any(w in txt for w in ("sad", "badha", "kastam", "edupu", "depressed", "lonely", "upset", "hurt", "బాధ")):
        mood = "sad"
    elif any(w in txt for w in ("stress", "tense", "tension", "overwhelmed", "tired", "exhausted", "headache", "chiraku", "బరువు")):
        mood = "stressed"
    elif any(w in txt for w in ("happy", "awesome", "great", "super", "bagundi", "khushi", "excited", "సంతోషం")):
        mood = "happy"
    elif emotion in ("sad", "scared", "angry", "happy", "laughing"):
        mood = emotion

    if not mood:
        return

    today = datetime.now().strftime("%Y-%m-%d")
    store = _load_json(MOOD_MEMORY_FILE, {"days": []})
    days = store.get("days", [])
    if not isinstance(days, list):
        days = []

    rec = next((d for d in days if d.get("date") == today), None)
    snippet = user_text.strip()[:90]
    if rec is None:
        days.append({
            "date": today,
            "mood": mood,
            "summary": snippet,
            "followed_up": False,
        })
    else:
        rec["mood"] = mood
        rec["summary"] = snippet
    store["days"] = days[-30:]
    _save_json(MOOD_MEMORY_FILE, store)


def forget_all_mood_memory() -> str:
    """Wipe local mood memory + greeter history cleanly ('forget everything')."""
    for p in (MOOD_MEMORY_FILE, BASE_DIR / "memory" / "greeter_state.json"):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    append_audit_log("forget_everything", "Mood memory and greeter history wiped.")
    return "Done అండీ. Local mood memory మరియు history పూర్తిగా delete చేశాను."


class ProactiveScheduler:
    """
    Non-blocking proactive evaluator + pending queue + delivery gate.
    Called every ~15s from main.py.
    """

    def __init__(self, deliver_fn: Callable[[ProactiveMessage], bool]):
        self._deliver_fn = deliver_fn
        self._queue: collections.deque[ProactiveMessage] = collections.deque()
        self._lock = threading.Lock()
        self._boot_ts = time.monotonic()
        self._last_unprompted_ts = 0.0
        self._continuous_active_secs = 0.0
        self._last_tick_ts = time.monotonic()
        self._last_water_ts = time.monotonic()
        self._last_battery_nudge_ts = 0.0
        self._state = _load_json(PROACTIVE_STATE_FILE, {})
        if not isinstance(self._state, dict):
            self._state = {}

    def _save_state(self) -> None:
        _save_json(PROACTIVE_STATE_FILE, self._state)

    def enqueue(self, msg: ProactiveMessage) -> None:
        with self._lock:
            # Avoid duplicate queued items
            if any(
                m.kind == msg.kind and m.reminder_id == msg.reminder_id and m.text == msg.text
                for m in self._queue
            ):
                return
            self._queue.append(msg)

    def _build_morning_briefing_text(self) -> str:
        name = get_effective_user_name() or "అండీ"
        city = load_settings().get("city") or "Hyderabad"
        parts = [f"శుభోదయం {name}! ఈ రోజు morning briefing ఇదిగో:"]

        # Weather
        try:
            from actions.weather_report import _fetch_live_weather
            w = _fetch_live_weather(city)
            if w:
                parts.append(w)
        except Exception:
            pass

        # Telugu Panchangam
        try:
            from actions.astrology import astrology_action
            p = astrology_action({"action": "panchangam", "city": city})
            if p:
                short_p = " ".join(p.splitlines()[:4]).strip()
                if short_p:
                    parts.append(f"ప్రాథమిక పంచాంగం: {short_p[:220]}.")
        except Exception:
            pass

        # Notes & pending reminders
        notes = _load_json(BASE_DIR / "memory" / "notes.json", [])
        pending_notes = [n.get("text", "") for n in notes if isinstance(n, dict) and not n.get("done")]
        if pending_notes:
            parts.append(f"మీ దగ్గర {len(pending_notes)} notes ఉన్నాయి (మొదటిది: {pending_notes[0][:50]}).")

        rems = _load_json(REMINDERS_FILE, [])
        pending_rems = [r for r in rems if isinstance(r, dict) and not r.get("acknowledged")]
        if pending_rems:
            parts.append(f"ఈ రోజు {len(pending_rems)} reminders సెట్ చేసి ఉన్నాయి.")

        return " ".join(parts)

    def _build_evening_summary_text(self) -> str:
        today = datetime.now().strftime("%Y-%m-%d")
        tools_used = 0
        if AUDIT_LOG_FILE.exists():
            try:
                for line in AUDIT_LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith(f"[{today}"):
                        tools_used += 1
            except Exception:
                pass

        notes = _load_json(BASE_DIR / "memory" / "notes.json", [])
        notes_today = sum(
            1 for n in notes
            if isinstance(n, dict) and str(n.get("created", "")).startswith(today)
        )

        study_mins = 0
        study_file = BASE_DIR / "memory" / "study_stats.json"
        st = _load_json(study_file, {})
        if isinstance(st, dict):
            study_mins = int(st.get("today_minutes", 0) or 0)

        name = get_effective_user_name() or "అండీ"
        return (
            f"Good evening {name}! ఈ రోజు మీరు {tools_used} actions/updates complete చేశారు, "
            f"{notes_today} notes add చేశారు"
            + (f", మరియు {study_mins} నిమిషాలు study చేశారు." if study_mins else ".")
            + " బాగా చేశారు — కాస్త రెస్ట్ తీసుకోండి!"
        )

    def _evaluate_reminders(self) -> None:
        items = _load_json(REMINDERS_FILE, [])
        if not isinstance(items, list) or not items:
            return
        now = time.time()
        dirty = False
        for it in items:
            if it.get("acknowledged"):
                continue
            trig = float(it.get("trigger_ts", 0))
            if not it.get("spoken_once") and now >= trig:
                it["spoken_once"] = True
                it["spoken_ts"] = now
                dirty = True
                msg = it.get("message", "Reminder")
                self.enqueue(ProactiveMessage(
                    kind="reminder",
                    text=f"Reminder అండీ: {msg}",
                    emotion=it.get("emotion", "surprised"),
                    prompted=True,
                    reminder_id=it.get("id", ""),
                ))
            elif (
                it.get("spoken_once")
                and not it.get("repeated")
                and not it.get("acknowledged")
                and (now - float(it.get("spoken_ts", 0))) >= 120.0
            ):
                it["repeated"] = True
                dirty = True
                msg = it.get("message", "Reminder")
                self.enqueue(ProactiveMessage(
                    kind="reminder",
                    text=f"మరోసారి గుర్తు చేస్తున్నాను అండీ: {msg}",
                    emotion="sad",
                    prompted=True,
                    reminder_id=it.get("id", "") + "_r2",
                ))
        if dirty:
            # Prune acknowledged/completed items older than 24h
            cutoff = now - 86400
            kept = [
                it for it in items
                if not (it.get("acknowledged") or it.get("repeated")) or float(it.get("trigger_ts", 0)) > cutoff
            ]
            _save_json(REMINDERS_FILE, kept)

    def _evaluate_mood_followup(self, today_str: str) -> None:
        if self._state.get("last_mood_followup_date") == today_str:
            return
        store = _load_json(MOOD_MEMORY_FILE, {"days": []})
        days = store.get("days", [])
        if not isinstance(days, list):
            return
        for rec in reversed(days):
            if rec.get("date") != today_str and not rec.get("followed_up"):
                if rec.get("mood") in ("sad", "stressed", "angry", "tired"):
                    rec["followed_up"] = True
                    _save_json(MOOD_MEMORY_FILE, store)
                    self._state["last_mood_followup_date"] = today_str
                    self._save_state()
                    name = get_effective_user_name() or "అండీ"
                    self.enqueue(ProactiveMessage(
                        kind="mood_followup",
                        text=f"హాయ్ {name}, నిన్న మీరు కాస్త {rec.get('mood')} గా ఉన్నారు కదా — ఈ రోజు ఎలా ఉన్నారు? అంతా ఓకే నా?",
                        emotion="sad",
                    ))
                break

    def _evaluate_wellbeing(self, cfg: dict, now: datetime) -> None:
        now_m = time.monotonic()
        dt = max(0.0, now_m - self._last_tick_ts)
        self._last_tick_ts = now_m

        idle_secs = get_windows_idle_seconds()
        if idle_secs < 120.0:
            self._continuous_active_secs += dt
        elif idle_secs > 600.0:
            self._continuous_active_secs = 0.0

        break_limit = float(cfg.get("break_minutes", 90)) * 60.0
        if self._continuous_active_secs >= break_limit:
            self._continuous_active_secs = 0.0
            self.enqueue(ProactiveMessage(
                kind="wellbeing",
                text="మీరు 90 నిమిషాలుగా కంటిన్యూస్‌గా పని చేస్తున్నారు అండీ. కళ్ళకి 5 నిమిషాలు break ఇచ్చి కాస్త నడవండి!",
                emotion="sad",
            ))

        water_limit = float(cfg.get("water_minutes", 60)) * 60.0
        if (now_m - self._last_water_ts) >= water_limit:
            self._last_water_ts = now_m
            self.enqueue(ProactiveMessage(
                kind="wellbeing",
                text="ఒక గ్లాసు మంచి నీళ్ళు తాగండి అండీ — stay hydrated!",
                emotion="happy",
            ))

        # Low battery (<20% unplugged, cooldown 30 min)
        try:
            import psutil
            bat = psutil.sensors_battery()
            low_pct = float(cfg.get("low_battery_pct", 20))
            if bat and not bat.power_plugged and bat.percent <= low_pct:
                if (now_m - self._last_battery_nudge_ts) > 1800:
                    self._last_battery_nudge_ts = now_m
                    self.enqueue(ProactiveMessage(
                        kind="wellbeing",
                        text=f"Battery {bat.percent:.0f}% మాత్రమే ఉంది అండీ, దయచేసి charger పెట్టండి!",
                        emotion="scared",
                    ))
        except Exception:
            pass

        # Midnight caring check (when quiet hours don't suppress or explicitly post-midnight active)
        today_str = now.strftime("%Y-%m-%d")
        if 0 <= now.hour < 4 and idle_secs < 90.0 and self._state.get("last_midnight_date") != today_str:
            self._state["last_midnight_date"] = today_str
            self._save_state()
            self.enqueue(ProactiveMessage(
                kind="wellbeing",
                text="అర్ధరాత్రి దాటింది, late ayyindi padukondi అండీ! నిద్ర చాలా ముఖ్యం.",
                emotion="sad",
            ))

    def tick(self, greet_done: bool, is_speaking: bool, last_user_speech_mono: float) -> None:
        """Evaluate scheduled triggers and deliver at most one queued message if safe."""
        cfg = load_settings().get("proactive", {})
        if not cfg.get("enabled", True):
            return

        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")

        if cfg.get("reminders", True):
            self._evaluate_reminders()

        if cfg.get("wellbeing_nudges", True):
            self._evaluate_wellbeing(cfg, now)

        # Morning briefing once per day after startup greeting & small settling pause
        if (
            cfg.get("morning_briefing", True)
            and greet_done
            and (time.monotonic() - self._boot_ts) >= 25.0
            and 5 <= now.hour < 12
            and self._state.get("last_briefing_date") != today_str
        ):
            self._state["last_briefing_date"] = today_str
            self._save_state()
            self.enqueue(ProactiveMessage(
                kind="briefing",
                text=self._build_morning_briefing_text(),
                emotion="happy",
            ))

        # Mood follow-up once per day
        if cfg.get("mood_memory", True) and greet_done:
            self._evaluate_mood_followup(today_str)

        # Evening summary once per day at or after evening_hour
        evening_hr = int(cfg.get("evening_hour", 21))
        if (
            cfg.get("evening_summary", True)
            and now.hour >= evening_hr
            and self._state.get("last_evening_date") != today_str
        ):
            self._state["last_evening_date"] = today_str
            self._save_state()
            self.enqueue(ProactiveMessage(
                kind="evening",
                text=self._build_evening_summary_text(),
                emotion="happy",
            ))

        # Delivery gate: quiet hours, active speech, call/fullscreen video
        if in_quiet_hours(now, cfg.get("quiet_hours_start", "23:00"), cfg.get("quiet_hours_end", "07:00")):
            return
        if is_speaking or (time.monotonic() - last_user_speech_mono) < 10.0:
            return
        busy, _why = is_user_busy_or_fullscreen()
        if busy:
            return

        with self._lock:
            if not self._queue:
                return
            msg = self._queue[0]
            cooldown_secs = float(cfg.get("cooldown_minutes", 20)) * 60.0
            if not msg.prompted and self._last_unprompted_ts > 0 and (time.monotonic() - self._last_unprompted_ts) < cooldown_secs:
                return
            self._queue.popleft()

        delivered = False
        try:
            delivered = bool(self._deliver_fn(msg))
        except Exception:
            delivered = False

        if delivered:
            if not msg.prompted:
                self._last_unprompted_ts = time.monotonic()
            append_audit_log(f"proactive_{msg.kind}", f"[{msg.emotion}] {msg.text[:100]}")
        else:
            # Re-queue if temporary delivery failure
            with self._lock:
                self._queue.appendleft(msg)
