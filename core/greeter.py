"""
core/greeter.py — Time-of-day bilingual Telugu/English greeting, online check,
away-duration resume tracking, SAPI offline voice (pyttsx3), and goodnight lock/sleep.
"""
from __future__ import annotations

import json
import random
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from core.settings_manager import BASE_DIR, get_effective_user_name, load_settings

STATE_FILE = BASE_DIR / "memory" / "greeter_state.json"
_boot_greeted = False
_tts_lock = threading.Lock()


def time_bucket(hour: int) -> str:
    """
    Time-of-day bucket:
      05-11:59 -> morning
      12-15:59 -> afternoon
      16-20:59 -> evening
      21-04:59 -> night (late_night flag when 00:00-04:59)
    """
    h = int(hour) % 24
    if 5 <= h <= 11:
        return "morning"
    if 12 <= h <= 15:
        return "afternoon"
    if 16 <= h <= 20:
        return "evening"
    return "night"


def is_late_night(hour: int) -> bool:
    return 0 <= (int(hour) % 24) <= 4


def check_internet(timeout: float = 2.5) -> bool:
    for host, port in (("1.1.1.1", 53), ("8.8.8.8", 53), ("generativelanguage.googleapis.com", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def wait_for_internet(max_seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + max(0.0, float(max_seconds))
    while time.monotonic() <= deadline:
        if check_internet(timeout=1.5):
            return True
        time.sleep(1.2)
    return False


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(data: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def record_activity() -> None:
    st = _load_state()
    st["last_active_ts"] = time.time()
    _save_state(st)


def should_greet_now(is_resume: bool = False) -> bool:
    global _boot_greeted
    cfg = load_settings().get("greeting", {})
    if not cfg.get("enabled", True):
        return False

    if not is_resume:
        if _boot_greeted:
            return False
        _boot_greeted = True
        return True

    # Resume check: greet again only if away longer than min_away_minutes
    min_away = float(cfg.get("min_away_minutes", 30)) * 60.0
    st = _load_state()
    last_active = float(st.get("last_active_ts") or 0.0)
    if last_active <= 0:
        return False
    return (time.time() - last_active) >= min_away


def mark_greeted() -> None:
    st = _load_state()
    now = time.time()
    st["last_greet_ts"] = now
    st["last_active_ts"] = now
    _save_state(st)


def speak_offline_sapi(text: str) -> None:
    """Speak text offline using Windows SAPI via pyttsx3 (non-crashing)."""
    msg = (text or "").strip()
    if not msg:
        return
    with _tts_lock:
        try:
            import pyttsx3
            eng = pyttsx3.init()
            eng.setProperty("rate", 172)
            eng.say(msg)
            eng.runAndWait()
            eng.stop()
        except Exception as e:
            print(f"[Greeter] SAPI TTS error: {e}")


def _gather_useful_context(online: bool) -> dict:
    info: dict[str, str] = {}
    now = datetime.now()
    info["date"] = now.strftime("%A, %d %B")

    # Pending notes
    try:
        notes_p = BASE_DIR / "memory" / "notes.json"
        if notes_p.exists():
            items = json.loads(notes_p.read_text(encoding="utf-8"))
            pending = [n for n in items if isinstance(n, dict) and not n.get("done")]
            if pending:
                info["reminders"] = f"{len(pending)} pending note(s) (top: {pending[0].get('text', '')[:40]})"
    except Exception:
        pass

    # Low battery check
    try:
        import psutil
        bat = psutil.sensors_battery()
        if bat and not bat.power_plugged and bat.percent <= 25:
            info["battery"] = f"Battery {bat.percent:.0f}% — charger pettukondi"
    except Exception:
        pass

    # One-sentence weather if online
    if online:
        try:
            city = load_settings().get("city") or "Hyderabad"
            from actions.weather_report import _fetch_live_weather
            w = _fetch_live_weather(city)
            if w:
                info["weather"] = w
        except Exception:
            pass

    return info


_FALLBACK_TEMPLATES = {
    "morning": [
        "శుభోదయం {who}! ఈ రోజు {date}. {extra} ఏదైనా పని ఉంటే చిన్ను అని పిలవండి!",
        "Good morning {who}! {date}. {extra} Ready ga unnanu, cheppandi!",
    ],
    "afternoon": [
        "హాయ్ {who}, good afternoon! ఈ రోజు {date}. {extra} ఏం చేద్దాం చెప్పండి?",
        "Hello {who}, శుభ మధ్యాహ్నం! {extra} Need anything? Just say Chinnu!",
    ],
    "evening": [
        "హాయ్ {who}, good evening! {extra} ఈ సాయంత్రం ఎలా గడిచింది?",
        "Good evening {who}! {date}. {extra} Nenu ikkade unnanu, cheppandi!",
    ],
    "night": [
        "హాయ్ {who}, good night! {extra} పని త్వరగా ముగించి రెస్ట్ తీసుకోండి.",
        "Good evening {who}! {extra} Emanna help kavala?",
    ],
    "late_night": [
        "అర్ధరాత్రి దాటింది {who}, ఇంకా మేల్కొనే ఉన్నారా? {extra} కాస్త నిద్ర పోండి, ఆరోగ్యం జాగ్రత్త!",
        "Late night ayyindi {who}! {extra} Please take some rest soon — padukondi!",
    ],
}


def build_greeting(online: bool, now: datetime | None = None) -> tuple[str, str]:
    """
    Generate (greeting_text, emotion_name) using LLM when online,
    with varied bilingual Telugu+English template fallbacks.
    """
    now = now or datetime.now()
    bucket = time_bucket(now.hour)
    late = is_late_night(now.hour)
    user_name = get_effective_user_name()
    who = user_name if user_name else "అండీ"
    ctx = _gather_useful_context(online=online)

    extra_parts = [v for k, v in ctx.items() if k in ("battery", "weather", "reminders")]
    extra = " ".join(extra_parts[:2])
    emotion = "sad" if late else "happy"

    if online:
        try:
            from memory.config_manager import get_gemini_key
            key = get_gemini_key()
            if key:
                from google import genai
                from google.genai import types
                persona_p = BASE_DIR / "core" / "prompt.txt"
                persona = persona_p.read_text(encoding="utf-8")[:900] if persona_p.exists() else ""
                prompt = (
                    f"{persona}\n\n"
                    f"Write ONE short, warm, human-sounding spoken greeting (max 2 sentences) mixing natural spoken Telugu and simple English.\n"
                    f"Time period: {'late night after midnight (caring about sleep)' if late else bucket}.\n"
                    f"User name: {user_name or '(not set)'}.\n"
                    f"Include ONE useful detail from: {json.dumps(ctx, ensure_ascii=False)}.\n"
                    f"Output ONLY the spoken greeting text, no quotes or markdown."
                )
                client = genai.Client(api_key=key)
                cfg = types.GenerateContentConfig(
                    temperature=0.85,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                )
                for m in ("gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest"):
                    try:
                        resp = client.models.generate_content(model=m, contents=prompt, config=cfg)
                        txt = (resp.text or "").strip().strip('"')
                        if txt:
                            return txt, emotion
                    except Exception:
                        continue
        except Exception:
            pass

    tmpl_key = "late_night" if late else bucket
    tmpl = random.choice(_FALLBACK_TEMPLATES[tmpl_key])
    return tmpl.format(who=who, date=ctx.get("date", ""), extra=extra).strip(), emotion


def request_goodnight_sleep(ui, sleep_mode: str = "lock") -> str:
    """Warm goodnight + sleepy face + core/confirm.py confirmation before lock/sleep."""
    try:
        if ui:
            ui.set_emotion("sleepy", 1.0, 6.0)
    except Exception:
        pass

    from core import confirm
    if confirm.pending_title():
        return "Confirmation already waiting on screen."

    def _do_power():
        if sys.platform != "win32":
            return "Goodnight!"
        if sleep_mode == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return "Putting PC to sleep. Goodnight!"
        import ctypes
        ctypes.windll.user32.LockWorkStation()
        return "Locked workstation. Goodnight!"

    return confirm.request(
        key="goodnight_power",
        title="Good Night — Lock / Sleep PC?",
        detail="Confirm to lock your screen now, or Cancel to stay awake.",
        run=_do_power,
    )
