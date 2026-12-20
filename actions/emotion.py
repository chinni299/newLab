"""
actions/emotion.py — Non-blocking facial emotion trigger tool for C.H.I.N.N.U OS.
"""
from __future__ import annotations


_VALID_EMOTIONS = (
    "neutral", "listening", "thinking", "speaking",
    "happy", "laughing", "angry", "sad", "compassion",
    "romantic", "love", "wink", "surprised", "confused",
    "shy", "smug", "scared", "sleepy",
)


def set_emotion_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    emo = (params.get("emotion") or "happy").strip().lower()
    if emo not in _VALID_EMOTIONS:
        emo = "neutral"

    try:
        intensity = max(0.0, min(1.0, float(params.get("intensity", 1.0))))
    except (TypeError, ValueError):
        intensity = 1.0

    try:
        hold = max(0.5, min(20.0, float(params.get("hold_seconds", 4.0))))
    except (TypeError, ValueError):
        hold = 4.0

    if player and hasattr(player, "set_emotion"):
        try:
            player.set_emotion(emo, intensity, hold)
        except Exception:
            pass

    return f"Expression set to {emo} ({intensity:.1f} for {hold:.1f}s)."


TOOL = {
    "name": "set_emotion",
    "description": (
        "Changes Chinnu's facial expression on the HUD immediately and non-blockingly. "
        "Call before or alongside your reply to match your emotion and tone."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "emotion": {
                "type": "STRING",
                "description": (
                    "One of: happy, laughing, angry, sad, compassion, romantic, "
                    "wink, surprised, confused, shy, smug, scared, sleepy, neutral"
                ),
            },
            "intensity": {
                "type": "NUMBER",
                "description": "Strength from 0.0 to 1.0 (default 1.0)",
            },
            "hold_seconds": {
                "type": "NUMBER",
                "description": "Seconds to hold expression before returning to base state (default 4.0)",
            },
        },
        "required": ["emotion"],
    },
    "handler": set_emotion_action,
}
