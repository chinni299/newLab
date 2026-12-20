"""
actions/clock.py — Local Windows system clock tool (`get_time`) for C.H.I.N.N.U OS.
"""
from __future__ import annotations

from datetime import datetime

_TELUGU_DAYS = {
    0: "సోమవారం",
    1: "మంగళవారం",
    2: "బుధవారం",
    3: "గురువారం",
    4: "శుక్రవారం",
    5: "శనివారం",
    6: "ఆదివారం",
}

_TELUGU_MONTHS = {
    1: "జనవరి",
    2: "ఫిబ్రవరి",
    3: "మార్చి",
    4: "ఏప్రిల్",
    5: "మే",
    6: "జూన్",
    7: "జూలై",
    8: "ఆగస్టు",
    9: "సెప్టెంబర్",
    10: "అక్టోబర్",
    11: "నవంబర్",
    12: "డిసెంబర్",
}


def _telugu_period(hour24: int) -> str:
    if 4 <= hour24 < 12:
        return "ఉదయం"
    if 12 <= hour24 < 16:
        return "మధ్యాహ్నం"
    if 16 <= hour24 < 20:
        return "సాయంత్రం"
    return "రాత్రి"


def _format_telugu_time(now: datetime) -> str:
    day_te = _TELUGU_DAYS.get(now.weekday(), now.strftime("%A"))
    month_te = _TELUGU_MONTHS.get(now.month, now.strftime("%B"))
    period = _telugu_period(now.hour)
    hour12 = now.hour % 12 or 12
    minute = now.minute
    if minute == 0:
        time_te = f"{period} {hour12} గంటలు"
    else:
        time_te = f"{period} {hour12} గంటల {minute} నిమిషాలు"
    return f"ఈరోజు {day_te}, {month_te} {now.day}, {now.year} — ప్రస్తుతం టైమ్ {time_te}."


def get_time_action(
    parameters: dict | None = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Return exact local date, time, weekday, and timezone from the system clock."""
    now = datetime.now().astimezone()
    tz_name = now.tzname() or "Local"
    utc_offset = now.strftime("%z")
    if len(utc_offset) == 5:
        utc_offset = f"UTC{utc_offset[:3]}:{utc_offset[3:]}"
    else:
        utc_offset = f"UTC{utc_offset}" if utc_offset else "UTC"

    date_str = now.strftime("%Y-%m-%d")
    weekday = now.strftime("%A")
    time_12h = now.strftime("%I:%M %p")
    time_24h = now.strftime("%H:%M:%S")
    telugu_spoken = _format_telugu_time(now)

    result = (
        f"Local time: {time_12h} ({time_24h}) | "
        f"Date: {weekday}, {now.strftime('%B %d, %Y')} ({date_str}) | "
        f"Timezone: {tz_name} ({utc_offset}) | "
        f"Telugu: {telugu_spoken}"
    )
    if player:
        try:
            player.write_log(f"[Clock] {time_12h} ({tz_name})")
        except Exception:
            pass
    return result


TOOL = {
    "name": "get_time",
    "description": (
        "Returns the exact current local time, date, weekday, and timezone from the "
        "computer's system clock, plus a Telugu-friendly spoken summary. "
        "ALWAYS call this tool for any question about time, date, day, or how long until something."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
        "required": [],
    },
    "handler": get_time_action,
}
