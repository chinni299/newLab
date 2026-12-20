"""
core/emotion_detect.py — Lightweight Telugu, Tenglish, and English keyword/pattern
emotion classifier used as a fallback when the LLM did not call set_emotion.
"""
from __future__ import annotations

import re


# Ordered by specificity & priority: (emotion, intensity, hold_seconds, compiled_regex)
_RULES: list[tuple[str, float, float, re.Pattern[str]]] = [
    (
        "wink",
        0.95,
        3.5,
        re.compile(
            r"\b(kanna\s*kottu|kannu\s*kottu|wink|winking|just\s*kidding|jk|teasing)\b|😉|😜|కన్ను\s*కొట్టు",
            re.IGNORECASE,
        ),
    ),
    (
        "romantic",
        0.95,
        4.5,
        re.compile(
            r"\b(i\s*love\s*you|love\s*you|love\s*u|luv\s*u|nuvvu\s*ante\s*(?:\w+\s+)?istam|"
            r"prema|premistunna|darling|sweetheart|jaan|bangaram|bujji|kiss\s*me|romantic|crush)\b"
            r"|❤️|😍|😘|💕|ప్రేమ|ఇష్టం",
            re.IGNORECASE,
        ),
    ),
    (
        "shy",
        0.90,
        4.0,
        re.compile(
            r"\b(so\s*cute|you\s*are\s*cute|youre\s*cute|cute|nuvvu\s*chala\s*baguntav|"
            r"andam|blush|siggu|siggestondi|handsome|gorgeous|flirt)\b|😳|🙈|సిగ్గు",
            re.IGNORECASE,
        ),
    ),
    (
        "angry",
        0.95,
        4.5,
        re.compile(
            r"\b(kopam|pichi|pichoda|pichidana|idiot|stupid|dumb|shut\s*up|useless|"
            r"waste\s*fellow|nonsense|get\s*lost|worst|hate\s*you|chetha|buddhi\s*leda|"
            r"chiraku|mad\s*at\s*you|angry)\b|😡|🤬|కోపం|పిచ్చి",
            re.IGNORECASE,
        ),
    ),
    (
        "scared",
        0.95,
        4.0,
        re.compile(
            r"\b(bhayam|bhayapadda|scared|afraid|terrified|horror|ghost|dayyam|"
            r"panic|help\s*me\s*scared|creepy)\b|😱|😨|భయం",
            re.IGNORECASE,
        ),
    ),
    (
        "sad",
        0.90,
        4.5,
        re.compile(
            r"\b(badha|baadha|kastam|kashtam|miss\s*avtunna|miss\s*you|hurt|crying|"
            r"cry|edustunna|sad|depressed|lonely|heartbroken|sorry\s*to\s*hear|"
            r"feeling\s*low|dukham|jala|jali|paapam)\b|😢|😭|💔|బాధ|కష్టం",
            re.IGNORECASE,
        ),
    ),
    (
        "laughing",
        0.95,
        3.5,
        re.compile(
            r"\b(haha+|hehe+|hihi+|lol+|lmao|rofl|navvu|navvostondi|hilarious|funny\s*joke)\b|😂|🤣",
            re.IGNORECASE,
        ),
    ),
    (
        "surprised",
        0.90,
        3.5,
        re.compile(
            r"\b(omg|oh\s*my\s*god|wow+|nijama|nijamga|really\??!|what\?!|"
            r"unbelievable|shocked|shocking|surprised|abbo+|ammo+)\b|😮|😲|🤯|నిజమా",
            re.IGNORECASE,
        ),
    ),
    (
        "confused",
        0.85,
        3.8,
        re.compile(
            r"\b(ardham\s*kaledu|artham\s*kaledu|ardham\s*avvadham\s*ledu|"
            r"confused|what\s*do\s*you\s*mean|dont\s*understand|don't\s*understand|"
            r"how\s*does\s*that\s*work|teliyadu|enti\s*idhi|meaning\s*enti)\b|🤔|😕|అర్థం\s*కాలేదు",
            re.IGNORECASE,
        ),
    ),
    (
        "smug",
        0.85,
        3.5,
        re.compile(
            r"\b(i\s*told\s*you|told\s*you\s*so|nenu\s*cheppa\s*kada|easy\s*peasy|"
            r"piece\s*of\s*cake|like\s*a\s*boss|swag|pro\s*move|chustava\s*naa\s*power)\b|😏|😎",
            re.IGNORECASE,
        ),
    ),
    (
        "sleepy",
        0.85,
        4.0,
        re.compile(
            r"\b(nidra|nidrostondi|sleepy|tired|exhausted|good\s*night|padukunta|"
            r"yawn|so\s*tired|alasi\s*poya)\b|😴|🥱|నిద్ర",
            re.IGNORECASE,
        ),
    ),
    (
        "happy",
        0.85,
        3.5,
        re.compile(
            r"\b(bagundi|baagundi|super+|awesome|great\s*job|well\s*done|thanks|thank\s*you|"
            r"dhanyavadalu|nice|brilliant|happy|santoshanga|yay|mast|keka|thop|amazing)\b"
            r"|😊|😄|🥳|👍|బాగుంది|సంతోషం",
            re.IGNORECASE,
        ),
    ),
]


def detect_emotion(text: str) -> tuple[str, float, float] | None:
    """
    Match Telugu, Tenglish, or English text to (emotion, intensity, hold_seconds).
    Returns None when no emotional cue is found.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    for emo, inten, hold, pat in _RULES:
        if pat.search(raw):
            return emo, inten, hold
    return None


def apply_fallback_emotion(text: str, ui_or_face) -> bool:
    """Detect emotion from text and apply to ui/face if matched. Returns True if applied."""
    match = detect_emotion(text)
    if match and ui_or_face and hasattr(ui_or_face, "set_emotion"):
        try:
            ui_or_face.set_emotion(*match)
            return True
        except Exception:
            pass
    return False
