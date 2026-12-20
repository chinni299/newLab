"""
actions/vision_pilot.py — Vision Auto-Click & Type Pilot.

Captures the live screen, uses Gemini Vision with normalized [0..1000]
coordinates to locate any button, link, icon, or input field described
by the user, maps coordinates accurately to pyautogui screen space (DPI-safe),
and smoothly clicks, double-clicks, right-clicks, hovers, or types into it.
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


API_CONFIG_PATH = _base_dir() / "config" / "api_keys.json"


def _get_api_key() -> str:
    from memory.config_manager import get_gemini_key
    key = get_gemini_key()
    if not key:
        raise KeyError("GEMINI_API_KEY missing in .env and config/api_keys.json")
    return key


def _locate_target_on_screen(target_desc: str) -> dict:
    """Take a screenshot and ask Gemini Vision for normalized (0..1000) x, y center."""
    import pyautogui
    from google import genai
    from google.genai import types

    shot = pyautogui.screenshot()
    # Resize copy to max 1280px wide for fast upload while preserving aspect ratio
    w_orig, h_orig = shot.size
    if w_orig > 1280:
        scale = 1280.0 / w_orig
        shot_send = shot.resize((1280, int(h_orig * scale)))
    else:
        shot_send = shot

    buf = io.BytesIO()
    shot_send.save(buf, format="JPEG", quality=85)
    img_bytes = buf.getvalue()

    prompt = (
        f"Locate the exact center of the UI element described as: '{target_desc}'.\n"
        "Return ONLY valid JSON with keys:\n"
        '  "found": true or false,\n'
        '  "x": integer from 0 to 1000 (horizontal coordinate, 0=left edge, 1000=right edge),\n'
        '  "y": integer from 0 to 1000 (vertical coordinate, 0=top edge, 1000=bottom edge),\n'
        '  "label": short description of what you found at that point.\n'
        "If the element is not visible on screen, set found=false."
    )

    client = genai.Client(api_key=_get_api_key())
    contents = [
        types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
        prompt,
    ]
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.0,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    last_err = None
    for model_name in (
        "gemini-2.5-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
    ):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=cfg,
            )
            raw = (resp.text or "").strip()
            if raw.startswith("```"):
                raw = raw.strip("`").lstrip("json").strip()
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except Exception as e:
            last_err = e
            continue

    raise RuntimeError(f"Vision grounding failed: {last_err}")


def _norm_to_screen(x_norm: float, y_norm: float, screen_w: int, screen_h: int) -> tuple[int, int]:
    """Map normalized [0..1000] coordinates safely to screen pixels."""
    xn = max(0.0, min(1000.0, float(x_norm)))
    yn = max(0.0, min(1000.0, float(y_norm)))
    px = max(1, min(screen_w - 2, int(round((xn / 1000.0) * screen_w))))
    py = max(1, min(screen_h - 2, int(round((yn / 1000.0) * screen_h))))
    return px, py


def _paste_text(text: str) -> None:
    import pyautogui
    try:
        import pyperclip
        pyperclip.copy(text)
        time.sleep(0.08)
        pyautogui.hotkey("ctrl", "v")
    except Exception:
        pyautogui.write(text, interval=0.02)


def vision_pilot_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    target = (params.get("target") or "").strip()
    action = (params.get("action") or "click").strip().lower()
    text = params.get("text") or ""
    press_enter = bool(params.get("press_enter", False))

    if not target and action != "scroll":
        return "Please describe which button, link, or field on screen you want me to interact with."

    try:
        import pyautogui
        pyautogui.FAILSAFE = True
    except ImportError:
        return "PyAutoGUI is not installed — cannot control mouse/keyboard."

    screen_w, screen_h = pyautogui.size()

    if action == "scroll" and not target:
        amt = -500 if (params.get("direction", "down").lower() == "down") else 500
        pyautogui.scroll(amt)
        return f"Scrolled {params.get('direction', 'down')} on screen."

    if player:
        player.write_log(f"SYS: Scanning screen for '{target}'…")

    loc = _locate_target_on_screen(target)
    if not loc.get("found"):
        return f"Could not find '{target}' visible on your screen right now."

    px, py = _norm_to_screen(loc.get("x", 500), loc.get("y", 500), screen_w, screen_h)
    found_label = loc.get("label") or target

    pyautogui.moveTo(px, py, duration=0.22)
    time.sleep(0.06)

    if action == "double_click":
        pyautogui.doubleClick(px, py)
        msg = f"Double-clicked '{found_label}' at ({px}, {py})."
    elif action == "right_click":
        pyautogui.rightClick(px, py)
        msg = f"Right-clicked '{found_label}' at ({px}, {py})."
    elif action in ("hover", "move"):
        msg = f"Moved cursor to '{found_label}' at ({px}, {py})."
    elif action in ("click_and_type", "type"):
        pyautogui.click(px, py)
        time.sleep(0.15)
        if text:
            _paste_text(str(text))
            time.sleep(0.08)
        if press_enter:
            pyautogui.press("enter")
        msg = f"Clicked '{found_label}' and typed text."
    elif action == "scroll":
        pyautogui.click(px, py)
        amt = -500 if (params.get("direction", "down").lower() == "down") else 500
        pyautogui.scroll(amt)
        msg = f"Scrolled {params.get('direction', 'down')} at '{found_label}'."
    else:
        pyautogui.click(px, py)
        msg = f"Clicked '{found_label}' at ({px}, {py})."

    if player:
        player.write_log(f"SYS: {msg}")
    return msg


TOOL = {
    "name": "vision_pilot",
    "description": (
        "Vision Auto-Click & Type Pilot: looks at the current screen, locates any "
        "button, link, video thumbnail, icon, or input box described by the user, "
        "and automatically moves the mouse to click, double-click, right-click, "
        "scroll, or type into it."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "target": {
                "type": "STRING",
                "description": "Visual description of what to click/type on (e.g., 'Download button', 'YouTube search bar', 'first video thumbnail', 'Chrome address bar')"
            },
            "action": {
                "type": "STRING",
                "description": "One of: click (default), double_click, right_click, hover, click_and_type, scroll"
            },
            "text": {
                "type": "STRING",
                "description": "Text to type when action='click_and_type'"
            },
            "press_enter": {
                "type": "BOOLEAN",
                "description": "Whether to press Enter after typing (for click_and_type)"
            },
            "direction": {
                "type": "STRING",
                "description": "Scroll direction: up or down (for action='scroll')"
            }
        },
        "required": ["target"]
    },
    "handler": vision_pilot_action,
}
