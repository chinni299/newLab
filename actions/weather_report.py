import json
import urllib.request
import webbrowser
from urllib.parse import quote_plus


def _fetch_live_weather(city: str) -> str | None:
    """Fetch live weather summary from wttr.in without requiring an API key."""
    url = f"https://wttr.in/{quote_plus(city)}?format=j1"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ChinnuAI/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        cur = (data.get("current_condition") or [{}])[0]
        if not cur:
            return None
        temp_c = cur.get("temp_C", "?")
        feels_c = cur.get("FeelsLikeC", temp_c)
        humidity = cur.get("humidity", "?")
        wind_kmph = cur.get("windspeedKmph", "?")
        desc_list = cur.get("weatherDesc") or [{}]
        cond = desc_list[0].get("value", "Clear")

        area_list = data.get("nearest_area") or [{}]
        area_name = ((area_list[0].get("areaName") or [{}])[0]).get("value") or city

        return (
            f"Weather in {area_name}: {cond}, {temp_c}°C "
            f"(feels like {feels_c}°C), humidity {humidity}%, wind {wind_kmph} km/h."
        )
    except Exception:
        return None


def weather_action(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    city = parameters.get("city")
    when = parameters.get("time", "today")

    if not city or not isinstance(city, str) or not city.strip():
        try:
            from core.settings_manager import load_settings
            city = (load_settings().get("city") or "").strip()
        except Exception:
            city = ""
        if not city:
            city = "Hyderabad"

    city = city.strip()
    when = (when or "today").strip()

    live = _fetch_live_weather(city)
    if live:
        _log(live, player)
        if session_memory:
            try:
                session_memory.set_last_search(query=f"weather in {city}", response=live)
            except Exception:
                pass
        return live

    # Fallback: open Google Weather if wttr.in is unreachable
    search_query = f"weather in {city} {when}"
    url = f"https://www.google.com/search?q={quote_plus(search_query)}"
    try:
        webbrowser.open(url)
    except Exception as e:
        msg = f"Could not fetch weather for {city}: {e}"
        _log(msg, player)
        return msg

    msg = f"Opened live weather forecast for {city}."
    _log(msg, player)
    return msg


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player:
        try:
            player.write_log(f"SYS: {message}")
        except Exception:
            pass


TOOL = {
    "name": "weather_report",
    "description": "Fetches live weather temperature, humidity, wind, and conditions for any city (defaults to the user's configured home city if city is omitted).",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {
                "type": "STRING",
                "description": "City name (e.g., Hyderabad, Vijayawada, Bengaluru). Optional — defaults to user's configured city."
            },
            "time": {
                "type": "STRING",
                "description": "Optional timeframe such as today or tomorrow"
            }
        },
        "required": []
    },
    "handler": weather_action,
}
