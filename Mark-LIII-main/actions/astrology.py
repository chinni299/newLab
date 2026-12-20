"""
actions/astrology.py — Advanced Vedic Astrology (Jyotishyam / Jathakam) tool.

Computes Nirayana (Lahiri Ayanamsa) Sun & Moon longitudes, Janma Rashi,
Janma Nakshatra + Pada, Vimshottari Mahadasha timeline, Lagna (Ascendant),
Today's Telugu Panchangam (Tithi, Vara, Nakshatra, Rahu Kalam, Abhijit),
Daily Gochara Rashi Phalalu, and Ashtakoota Marriage Compatibility.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


PROFILE_FILE = _base_dir() / "memory" / "astrology_profile.json"

# (English, Telugu, Ruling Graha, Element, Lucky Colors, Lucky Numbers)
RASHIS = [
    ("Mesha (Aries)",       "మేషం",       "Mangala (Mars)",   "Fire",  "Red, Coral",      "1, 9"),
    ("Vrishabha (Taurus)",  "వృషభం",      "Shukra (Venus)",   "Earth", "White, Green",    "2, 6"),
    ("Mithuna (Gemini)",    "మిథునం",     "Budha (Mercury)",  "Air",   "Green, Yellow",   "3, 5"),
    ("Karkataka (Cancer)",  "కర్కాటకం",   "Chandra (Moon)",   "Water", "White, Silver",   "2, 7"),
    ("Simha (Leo)",         "సింహం",      "Surya (Sun)",      "Fire",  "Gold, Orange",    "1, 4"),
    ("Kanya (Virgo)",       "కన్య",       "Budha (Mercury)",  "Earth", "Emerald, Cream",  "5, 6"),
    ("Tula (Libra)",        "తుల",        "Shukra (Venus)",   "Air",   "Sky Blue, White", "6, 8"),
    ("Vrischika (Scorpio)", "వృశ్చికం",   "Mangala (Mars)",   "Water", "Maroon, Red",     "8, 9"),
    ("Dhanu (Sagittarius)", "ధనుస్సు",    "Guru (Jupiter)",   "Fire",  "Yellow, Saffron", "3, 9"),
    ("Makara (Capricorn)",  "మకరం",       "Shani (Saturn)",   "Earth", "Navy, Charcoal",  "4, 8"),
    ("Kumbha (Aquarius)",   "కుంభం",      "Shani (Saturn)",   "Air",   "Electric Blue",   "4, 8"),
    ("Meena (Pisces)",      "మీనం",       "Guru (Jupiter)",   "Water", "Golden Yellow",   "3, 7"),
]

# 27 Nakshatras: (English, Telugu, Vimshottari Lord, Dasha Years)
NAKSHATRAS = [
    ("Ashwini",           "అశ్విని",       "Ketu",    7),
    ("Bharani",           "భరణి",         "Shukra",  20),
    ("Krittika",          "కృత్తిక",      "Surya",   6),
    ("Rohini",            "రోహిణి",       "Chandra", 10),
    ("Mrigashira",        "మృగశిర",       "Mangala", 7),
    ("Ardra",             "ఆర్ద్ర",       "Rahu",    18),
    ("Punarvasu",         "పునర్వసు",     "Guru",    16),
    ("Pushya",            "పుష్యమి",      "Shani",   19),
    ("Ashlesha",          "ఆశ్లేష",       "Budha",   17),
    ("Magha",             "మఖ",           "Ketu",    7),
    ("Purva Phalguni",    "పుబ్బ",        "Shukra",  20),
    ("Uttara Phalguni",   "ఉత్తర",        "Surya",   6),
    ("Hasta",             "హస్త",         "Chandra", 10),
    ("Chitra",            "చిత్త",        "Mangala", 7),
    ("Swati",             "స్వాతి",       "Rahu",    18),
    ("Vishakha",          "విశాఖ",        "Guru",    16),
    ("Anuradha",          "అనూరాధ",       "Shani",   19),
    ("Jyeshtha",          "జ్యేష్ఠ",      "Budha",   17),
    ("Mula",              "మూల",          "Ketu",    7),
    ("Purva Ashadha",     "పూర్వాషాఢ",    "Shukra",  20),
    ("Uttara Ashadha",    "ఉత్తరాషాఢ",    "Surya",   6),
    ("Shravana",          "శ్రవణం",       "Chandra", 10),
    ("Dhanishta",         "ధనిష్ఠ",       "Mangala", 7),
    ("Shatabhisha",       "శతభిషం",      "Rahu",    18),
    ("Purva Bhadrapada",  "పూర్వాభాద్ర",  "Guru",    16),
    ("Uttara Bhadrapada", "ఉత్తరాభాద్ర",  "Shani",   19),
    ("Revati",            "రేవతి",        "Budha",   17),
]

DASHA_ORDER = [
    ("Ketu", 7), ("Shukra", 20), ("Surya", 6), ("Chandra", 10),
    ("Mangala", 7), ("Rahu", 18), ("Guru", 16), ("Shani", 19), ("Budha", 17),
]

TITHIS = [
    "Pratipada (పాడ్యమి)", "Dwitiya (విదియ)", "Tritiya (తదియ)", "Chaturthi (చవితి)",
    "Panchami (పంచమి)", "Shashthi (షష్ఠి)", "Saptami (సప్తమి)", "Ashtami (అష్టమి)",
    "Navami (నవమి)", "Dashami (దశమి)", "Ekadashi (ఏకాదశి)", "Dwadashi (ద్వాదశి)",
    "Trayodashi (త్రయోదశి)", "Chaturdashi (చతుర్దశి)", "Purnima (పౌర్ణమి)",
    "Pratipada (పాడ్యమి)", "Dwitiya (విదియ)", "Tritiya (తదియ)", "Chaturthi (చవితి)",
    "Panchami (పంచమి)", "Shashthi (షష్ఠి)", "Saptami (సప్తమి)", "Ashtami (అష్టమి)",
    ("Navami (నవమి)"), "Dashami (దశమి)", "Ekadashi (ఏకాదశి)", "Dwadashi (ద్వాదశి)",
    "Trayodashi (త్రయోదశి)", "Chaturdashi (చతుర్దశి)", "Amavasya (అమావాస్య)",
]

VARAS = [
    ("Somavara (Monday)",   "సోమవారం",     "Chandra (Moon)",    "07:30 – 09:00 AM"),
    ("Mangalavara (Tuesday)","మంగళవారం",   "Mangala (Mars)",    "03:00 – 04:30 PM"),
    ("Budhavara (Wednesday)","బుధవారం",    "Budha (Mercury)",   "12:00 – 01:30 PM"),
    ("Guruvara (Thursday)", "గురువారం",    "Guru (Jupiter)",    "01:30 – 03:00 PM"),
    ("Shukravara (Friday)", "శుక్రవారం",   "Shukra (Venus)",    "10:30 AM – 12:00 PM"),
    ("Shanivara (Saturday)","శనివారం",     "Shani (Saturn)",    "09:00 – 10:30 AM"),
    ("Ravivara (Sunday)",   "ఆదివారం",     "Surya (Sun)",       "04:30 – 06:00 PM"),
]

CITIES = {
    "hyderabad": (17.385, 78.487),
    "vijayawada": (16.506, 80.648),
    "visakhapatnam": (17.687, 83.218),
    "vizag": (17.687, 83.218),
    "tirupati": (13.629, 79.419),
    "warangal": (17.969, 79.594),
    "guntur": (16.307, 80.436),
    "rajahmundry": (17.001, 81.804),
    "kakinada": (16.989, 82.248),
    "nellore": (14.443, 79.986),
    "kurnool": (15.828, 78.037),
    "bengaluru": (12.972, 77.595),
    "bangalore": (12.972, 77.595),
    "chennai": (13.083, 80.271),
    "mumbai": (19.076, 72.878),
    "delhi": (28.614, 77.209),
}


def _julian_day(dt_utc: datetime) -> float:
    y, m = dt_utc.year, dt_utc.month
    d = dt_utc.day + (dt_utc.hour + dt_utc.minute / 60.0 + dt_utc.second / 3600.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5


def _norm360(deg: float) -> float:
    return deg % 360.0


def _lahiri_ayanamsa(jd: float) -> float:
    # Accurate Chitrapaksha / Lahiri ayanamsa approximation around J2000
    t_years = (jd - 2451545.0) / 365.25
    return 23.8530 + 0.013969 * t_years


def _sun_tropical_lon(jd: float) -> float:
    d = jd - 2451545.0
    g = math.radians(_norm360(357.529 + 0.98560028 * d))
    q = _norm360(280.459 + 0.98564736 * d)
    return _norm360(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))


def _moon_tropical_lon(jd: float) -> float:
    d = jd - 2451545.0
    l0 = _norm360(218.316 + 13.176396 * d)
    m = math.radians(_norm360(134.963 + 13.064993 * d))
    f = math.radians(_norm360(93.272 + 13.229350 * d))
    d_ang = math.radians(_norm360(297.850 + 12.190749 * d))
    lon = (
        l0
        + 6.289 * math.sin(m)
        + 1.274 * math.sin(2 * d_ang - m)
        + 0.658 * math.sin(2 * d_ang)
        + 0.214 * math.sin(2 * m)
        - 0.186 * math.sin(math.radians(_norm360(357.529 + 0.98560028 * d)))
        - 0.114 * math.sin(2 * f)
    )
    return _norm360(lon)


def _ascendant_sidereal(jd: float, lat: float, lon: float) -> float:
    t = (jd - 2451545.0) / 36525.0
    gmst = _norm360(280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * t * t)
    lst = math.radians(_norm360(gmst + lon))
    eps = math.radians(23.439291 - 0.0130042 * t)
    lat_r = math.radians(lat)
    y = -math.cos(lst)
    x = math.sin(lst) * math.cos(eps) + math.tan(lat_r) * math.sin(eps)
    asc_trop = _norm360(math.degrees(math.atan2(y, x)))
    return _norm360(asc_trop - _lahiri_ayanamsa(jd))


def _sidereal_positions(dt_ist: datetime, lat: float = 17.385, lon: float = 78.487) -> dict:
    dt_utc = dt_ist - timedelta(hours=5, minutes=30)
    jd = _julian_day(dt_utc)
    ayan = _lahiri_ayanamsa(jd)
    sun_sid = _norm360(_sun_tropical_lon(jd) - ayan)
    moon_sid = _norm360(_moon_tropical_lon(jd) - ayan)
    lagna_sid = _ascendant_sidereal(jd, lat, lon)

    moon_rashi_idx = int(moon_sid // 30.0)
    sun_rashi_idx = int(sun_sid // 30.0)
    lagna_idx = int(lagna_sid // 30.0)

    nak_span = 360.0 / 27.0
    nak_idx = int(moon_sid // nak_span) % 27
    nak_rem_frac = (moon_sid % nak_span) / nak_span
    pada = int(nak_rem_frac * 4) + 1

    # Tithi (12 deg diff between Moon and Sun)
    diff = _norm360(moon_sid - sun_sid)
    tithi_idx = int(diff // 12.0) % 30
    paksha = "Shukla Paksha (శుక్ల పక్షం)" if tithi_idx < 15 else "Krishna Paksha (కృష్ణ పక్షం)"

    return {
        "sun_lon": sun_sid,
        "moon_lon": moon_sid,
        "moon_rashi_idx": moon_rashi_idx,
        "sun_rashi_idx": sun_rashi_idx,
        "lagna_idx": lagna_idx,
        "nak_idx": nak_idx,
        "nak_rem_frac": 1.0 - nak_rem_frac,
        "pada": pada,
        "tithi_idx": tithi_idx,
        "paksha": paksha,
    }


def _compute_vimshottari(dob: datetime, nak_idx: int, rem_frac: float) -> tuple[str, int, int]:
    lord_name, dasha_yrs = NAKSHATRAS[nak_idx][2], NAKSHATRAS[nak_idx][3]
    start_idx = next(i for i, (n, _) in enumerate(DASHA_ORDER) if n == lord_name)
    age_years = (datetime.now() - dob).total_seconds() / (365.2425 * 86400.0)
    elapsed = 0.0
    first_rem = dasha_yrs * rem_frac
    if age_years < first_rem:
        return lord_name, dob.year, dob.year + round(first_rem)
    elapsed = first_rem
    idx = (start_idx + 1) % 9
    for _ in range(18):
        name, yrs = DASHA_ORDER[idx]
        if age_years < elapsed + yrs:
            start_yr = dob.year + int(elapsed)
            return name, start_yr, start_yr + yrs
        elapsed += yrs
        idx = (idx + 1) % 9
    return lord_name, dob.year, dob.year + dasha_yrs


def _parse_dob(dob_str: str, tob_str: str = "12:00") -> datetime | None:
    dob_str = (dob_str or "").strip()
    tob_str = (tob_str or "12:00").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            d = datetime.strptime(dob_str, fmt)
            try:
                t = datetime.strptime(tob_str, "%H:%M")
                return d.replace(hour=t.hour, minute=t.minute)
            except Exception:
                return d.replace(hour=12, minute=0)
        except Exception:
            continue
    return None


def _save_profile(data: dict) -> None:
    PROFILE_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROFILE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _load_profile() -> dict:
    if not PROFILE_FILE.exists():
        return {}
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _find_rashi_idx(name: str) -> int | None:
    nl = (name or "").strip().lower()
    if not nl:
        return None
    for idx, (en, te, *_rest) in enumerate(RASHIS):
        if nl in en.lower() or nl in te:
            return idx
    aliases = {
        "aries": 0, "mesha": 0, "taurus": 1, "vrishabha": 1, "gemini": 2, "mithuna": 2,
        "cancer": 3, "karkataka": 3, "leo": 4, "simha": 4, "virgo": 5, "kanya": 5,
        "libra": 6, "tula": 6, "scorpio": 7, "vrischika": 7, "sagittarius": 8, "dhanu": 8,
        "capricorn": 9, "makara": 9, "aquarius": 10, "kumbha": 10, "pisces": 11, "meena": 11,
    }
    for k, v in aliases.items():
        if k in nl:
            return v
    return None


def _birth_chart(params: dict) -> str:
    prof = _load_profile()
    dob_s = (params.get("dob") or prof.get("dob") or "").strip()
    tob_s = (params.get("birth_time") or prof.get("birth_time") or "12:00").strip()
    city = (params.get("city") or prof.get("city") or "Hyderabad").strip()

    dt = _parse_dob(dob_s, tob_s)
    if not dt:
        return (
            "Please share your Date of Birth (e.g., 1999-05-14 or 14-05-1999), "
            "and optionally birth time & city so I can compute your exact Vedic Jathakam!"
        )

    lat, lon = CITIES.get(city.lower(), (17.385, 78.487))
    pos = _sidereal_positions(dt, lat, lon)
    r_idx = pos["moon_rashi_idx"]
    n_idx = pos["nak_idx"]
    l_idx = pos["lagna_idx"]
    dasha, d_start, d_end = _compute_vimshottari(dt, n_idx, pos["nak_rem_frac"])

    _save_profile({
        "dob": dt.strftime("%Y-%m-%d"),
        "birth_time": dt.strftime("%H:%M"),
        "city": city,
        "rashi_idx": r_idx,
        "nak_idx": n_idx,
    })

    r_en, r_te, lord, elem, colors, nums = RASHIS[r_idx]
    n_en, n_te, n_lord, _ = NAKSHATRAS[n_idx]
    l_en, l_te, *_ = RASHIS[l_idx]

    return (
        f"Vedic Birth Chart (Jathakam) — {dt.strftime('%d %b %Y, %I:%M %p')} ({city}):\n"
        f"• Janma Rashi (Moon Sign): {r_en} / {r_te} (Lord: {lord}, Element: {elem})\n"
        f"• Janma Nakshatra: {n_en} ({n_te}), Pada {pos['pada']} (Lord: {n_lord})\n"
        f"• Lagna (Ascendant): {l_en} / {l_te}\n"
        f"• Sun Sign (Nirayana): {RASHIS[pos['sun_rashi_idx']][0]}\n"
        f"• Current Vimshottari Mahadasha: {dasha} Mahadasha ({d_start} – {d_end})\n"
        f"• Lucky Colors: {colors} | Lucky Numbers: {nums}"
    )


def _panchangam() -> str:
    now = datetime.now()
    pos = _sidereal_positions(now)
    vara_en, vara_te, v_lord, rahu = VARAS[now.weekday()]
    m_rashi = RASHIS[pos["moon_rashi_idx"]]
    nak = NAKSHATRAS[pos["nak_idx"]]
    tithi = TITHIS[pos["tithi_idx"]]
    return (
        f"Today's Telugu Panchangam ({now.strftime('%d %b %Y')}):\n"
        f"• Vara: {vara_en} / {vara_te} (Ruler: {v_lord})\n"
        f"• Paksha & Tithi: {pos['paksha']} — {tithi}\n"
        f"• Today's Nakshatra: {nak[0]} ({nak[1]}), Pada {pos['pada']}\n"
        f"• Today's Moon Rashi: {m_rashi[0]} / {m_rashi[1]}\n"
        f"• Rahu Kalam (Avoid new starts): {rahu}\n"
        f"• Abhijit Muhurtam (Auspicious): 11:45 AM – 12:35 PM"
    )


def _daily_horoscope(params: dict) -> str:
    prof = _load_profile()
    r_idx = _find_rashi_idx(params.get("rashi") or "")
    if r_idx is None:
        if params.get("dob"):
            dt = _parse_dob(params["dob"], params.get("birth_time") or "12:00")
            if dt:
                r_idx = _sidereal_positions(dt)["moon_rashi_idx"]
        elif "rashi_idx" in prof:
            r_idx = prof["rashi_idx"]

    if r_idx is None:
        return "Tell me your Rashi (e.g. Mesha, Simha, Kanya) or Date of Birth so I can give your today's horoscope!"

    now = datetime.now()
    today_pos = _sidereal_positions(now)
    transit_house = ((today_pos["moon_rashi_idx"] - r_idx) % 12) + 1
    r_en, r_te, lord, elem, colors, nums = RASHIS[r_idx]

    if transit_house in (1, 3, 6, 7, 10, 11):
        mood = "Shubha / Favorable (శుభ ఫలితాలు)"
        advice = "Strong day for career initiatives, important conversations, and financial clarity."
    elif transit_house in (4, 8, 12):
        mood = "Mixed / Caution (జాగ్రత్త అవసరం)"
        advice = "Avoid impulsive decisions or arguments today; focus on steady routine and calmness."
    else:
        mood = "Balanced / Steady (మధ్యస్థ ఫలితాలు)"
        advice = "Good day for planning, family time, and completing pending work smoothly."

    return (
        f"Daily Rashi Phalalu ({now.strftime('%d %b %Y')}) — {r_en} ({r_te}):\n"
        f"• Chandra Transit House: {transit_house}th House from Janma Rashi\n"
        f"• Overall Indication: {mood}\n"
        f"• Guidance: {advice}\n"
        f"• Lucky Colors: {colors} | Lucky Numbers: {nums} | Ruling Planet: {lord}"
    )


def _compatibility(params: dict) -> str:
    r1 = _find_rashi_idx(params.get("rashi") or params.get("person1") or "")
    r2 = _find_rashi_idx(params.get("partner_rashi") or params.get("person2") or "")
    if r1 is None or r2 is None:
        return "Please provide both Rashis (e.g., Mesha and Tula) to check Ashtakoota compatibility."
    diff = (r2 - r1) % 12
    # Classic Rashi Bhakoota / Maitri scoring model
    score_map = {
        0: 28, 1: 18, 2: 26, 3: 24, 4: 29, 5: 16,
        6: 31, 7: 15, 8: 29, 9: 24, 10: 27, 11: 19,
    }
    gunas = score_map.get(diff, 22)
    verdict = "Excellent Match (అత్యుత్తమ పొంతన)" if gunas >= 26 else ("Good Match (మంచి పొంతన)" if gunas >= 20 else "Moderate — Remedies advised (మధ్యస్థం)")
    return (
        f"Jyotishyam Compatibility:\n"
        f"• Partner 1: {RASHIS[r1][0]} ({RASHIS[r1][1]})\n"
        f"• Partner 2: {RASHIS[r2][0]} ({RASHIS[r2][1]})\n"
        f"• Estimated Gunas: {gunas} / 36 — {verdict}"
    )


def astrology_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "horoscope").strip().lower()

    if action in ("birth_chart", "kundli", "jathakam", "chart"):
        res = _birth_chart(params)
    elif action in ("panchangam", "panchang", "today"):
        res = _panchangam()
    elif action in ("compatibility", "match", "marriage"):
        res = _compatibility(params)
    else:
        res = _daily_horoscope(params)

    if player:
        try:
            player.write_log(f"SYS: {res.splitlines()[0]}")
            player.show_content("JYOTISHYAM / ASTROLOGY", res)
        except Exception:
            pass
    return res


TOOL = {
    "name": "vedic_astrology",
    "description": (
        "Vedic Astrology (Jyotishyam / Jathakalu): computes birth chart (Janma Rashi, "
        "Nakshatra, Pada, Lagna, current Vimshottari Mahadasha), Today's Telugu Panchangam "
        "(Tithi, Rahu Kalam, Nakshatra), Daily Rashi Phalalu (horoscope), and Marriage Compatibility."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: horoscope, birth_chart, panchangam, compatibility"
            },
            "dob": {
                "type": "STRING",
                "description": "Date of birth (YYYY-MM-DD or DD-MM-YYYY)"
            },
            "birth_time": {
                "type": "STRING",
                "description": "Birth time in 24h HH:MM format (optional, e.g., 14:30)"
            },
            "city": {
                "type": "STRING",
                "description": "Birth city (optional, e.g., Hyderabad, Vijayawada)"
            },
            "rashi": {
                "type": "STRING",
                "description": "Zodiac/Rashi name (e.g., Mesha, Simha, Aries, Leo)"
            },
            "partner_rashi": {
                "type": "STRING",
                "description": "Second person's Rashi for action='compatibility'"
            }
        },
        "required": ["action"]
    },
    "handler": astrology_action,
}
