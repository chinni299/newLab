"""
ui/face.py — Pure QPainter expressive vector robot face for C.H.I.N.N.U OS.

CPU-only friendly:
  - Pure QPainter paths (no images, no QtWebEngine)
  - Capped at 30 fps (33 ms timer)
  - Precomputed QPainterPaths for overlays & eye shapes
  - Critically damped spring (~250 ms) on every continuous parameter
  - Pauses automatically when minimized / hidden
  - Optional low_power mode disables particles, hearts, steam & blur glow layers
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QMenu, QWidget


ALL_EMOTIONS = [
    "neutral",
    "listening",
    "thinking",
    "speaking",
    "happy",
    "laughing",
    "angry",
    "sad",
    "compassion",
    "romantic",
    "love",
    "wink",
    "surprised",
    "confused",
    "shy",
    "smug",
    "scared",
    "sleepy",
]

# Canonical preset names for UI cycling/menus (16 distinct emotions)
CANONICAL_EMOTIONS = [
    "neutral",
    "listening",
    "thinking",
    "speaking",
    "happy",
    "laughing",
    "angry",
    "sad",
    "romantic",
    "wink",
    "surprised",
    "confused",
    "shy",
    "smug",
    "scared",
    "sleepy",
]

EMOTION_PRIORITY = {
    "scared": 10,
    "angry": 9,
    "surprised": 8,
    "laughing": 7,
    "sad": 6,
    "compassion": 6,
    "romantic": 6,
    "love": 6,
    "wink": 6,
    "shy": 5,
    "happy": 4,
    "confused": 4,
    "smug": 4,
    "sleepy": 2,
    "speaking": 1,
    "listening": 1,
    "thinking": 1,
    "neutral": 1,
    "offline": 1,
}


@dataclass
class _Spring:
    val: float
    vel: float = 0.0

    def step(self, target: float, dt: float, omega: float = 16.0) -> float:
        """Critically damped spring (~250 ms settling at omega=16 rad/s)."""
        x = self.val - target
        exp_term = math.exp(-omega * dt)
        new_x = (x + (self.vel + omega * x) * dt) * exp_term
        self.vel = (self.vel - omega * (self.vel + omega * x) * dt) * exp_term
        self.val = target + new_x
        return self.val


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = _clamp(t, 0.0, 1.0)
    return QColor(
        int(c1.red() + (c2.red() - c1.red()) * t),
        int(c1.green() + (c2.green() - c1.green()) * t),
        int(c1.blue() + (c2.blue() - c1.blue()) * t),
        int(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


def _build_heart_path() -> QPainterPath:
    """Unit heart centered near (0, 0) in [-1..1] box."""
    p = QPainterPath()
    p.moveTo(0.0, 0.78)
    p.cubicTo(-0.95, 0.25, -1.05, -0.55, -0.45, -0.78)
    p.cubicTo(-0.15, -0.88, 0.0, -0.55, 0.0, -0.35)
    p.cubicTo(0.0, -0.55, 0.15, -0.88, 0.45, -0.78)
    p.cubicTo(1.05, -0.55, 0.95, 0.25, 0.0, 0.78)
    p.closeSubpath()
    return p


def _build_star_path() -> QPainterPath:
    """4-point sparkle star in [-1..1] box."""
    p = QPainterPath()
    pts = []
    for i in range(8):
        ang = i * math.pi / 4.0
        r = 1.0 if i % 2 == 0 else 0.34
        pts.append(QPointF(math.cos(ang) * r, math.sin(ang) * r))
    p.moveTo(pts[0])
    for pt in pts[1:]:
        p.lineTo(pt)
    p.closeSubpath()
    return p


def _build_drop_path() -> QPainterPath:
    """Teardrop / sweat drop pointing up in [-1..1] box."""
    p = QPainterPath()
    p.moveTo(0.0, -1.0)
    p.cubicTo(0.55, -0.2, 0.85, 0.25, 0.65, 0.65)
    p.cubicTo(0.4, 1.0, -0.4, 1.0, -0.65, 0.65)
    p.cubicTo(-0.85, 0.25, -0.55, -0.2, 0.0, -1.0)
    p.closeSubpath()
    return p


def _build_vein_path() -> QPainterPath:
    """Anime-style anger cross-vein mark in [-1..1] box."""
    p = QPainterPath()
    # 4 curved L-brackets facing outward
    for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        p.moveTo(sx * 0.2, sy * 0.85)
        p.quadTo(sx * 0.25, sy * 0.25, sx * 0.85, sy * 0.2)
    return p


# Emotion preset dictionary: defaults merged over neutral baseline.
_NEUTRAL_BASE = {
    "eye_open_l": 1.0,
    "eye_open_r": 1.0,
    "eye_squint_l": 0.0,
    "eye_squint_r": 0.0,
    "eye_curve_l": 0.0,
    "eye_curve_r": 0.0,
    "eye_shape": "round",
    "pupil_x": 0.0,
    "pupil_y": 0.0,
    "pupil_size": 1.0,
    "brow_angle_l": 0.0,
    "brow_angle_r": 0.0,
    "brow_height_l": 0.0,
    "brow_height_r": 0.0,
    "mouth_curve": 0.22,
    "mouth_open": 0.0,
    "mouth_width": 0.85,
    "mouth_wavy": 0.0,
    "mouth_grit": 0.0,
    "blush": 0.08,
    "head_tilt": 0.0,
    "head_y": 0.0,
    "shake": 0.0,
    "tint": None,
    "tint_mix": 0.0,
    "overlay": "none",
    "blink_rate": 1.0,
    "extra_gloss": 0.0,
}

_PRESETS: dict[str, dict] = {
    "neutral": {},
    "listening": {
        "eye_open_l": 1.08,
        "eye_open_r": 1.08,
        "brow_height_l": 0.22,
        "brow_height_r": 0.22,
        "mouth_curve": 0.28,
        "head_tilt": 0.08,
        "blush": 0.12,
    },
    "thinking": {
        "eye_open_l": 0.92,
        "eye_open_r": 0.92,
        "pupil_x": -0.55,
        "pupil_y": -0.52,
        "brow_height_l": 0.45,
        "brow_height_r": -0.1,
        "brow_angle_l": -0.2,
        "mouth_curve": 0.0,
        "mouth_width": 0.55,
        "head_tilt": -0.07,
        "overlay": "dots",
        "tint": "#ffd000",
        "tint_mix": 0.35,
    },
    "speaking": {
        "eye_open_l": 1.02,
        "eye_open_r": 1.02,
        "mouth_curve": 0.35,
        "mouth_width": 0.95,
        "blush": 0.16,
    },
    "happy": {
        "eye_curve_l": 1.0,
        "eye_curve_r": 1.0,
        "eye_open_l": 0.72,
        "eye_open_r": 0.72,
        "brow_height_l": 0.35,
        "brow_height_r": 0.35,
        "mouth_curve": 0.92,
        "mouth_width": 1.15,
        "mouth_open": 0.18,
        "blush": 0.55,
        "tint": "#00ff9d",
        "tint_mix": 0.32,
        "overlay": "sparkle",
    },
    "laughing": {
        "eye_curve_l": 1.0,
        "eye_curve_r": 1.0,
        "eye_open_l": 0.65,
        "eye_open_r": 0.65,
        "brow_height_l": 0.45,
        "brow_height_r": 0.45,
        "mouth_curve": 1.0,
        "mouth_open": 0.85,
        "mouth_width": 1.2,
        "blush": 0.75,
        "shake": 0.35,
        "tint": "#ffbe3b",
        "tint_mix": 0.38,
        "overlay": "tears",
    },
    "angry": {
        "eye_open_l": 0.68,
        "eye_open_r": 0.68,
        "eye_squint_l": 0.75,
        "eye_squint_r": 0.75,
        "pupil_size": 0.78,
        "brow_angle_l": 0.85,
        "brow_angle_r": -0.85,
        "brow_height_l": -0.45,
        "brow_height_r": -0.45,
        "mouth_curve": -0.82,
        "mouth_open": 0.25,
        "mouth_width": 0.95,
        "mouth_grit": 0.95,
        "blush": 0.0,
        "shake": 0.45,
        "tint": "#ff283c",
        "tint_mix": 0.88,
        "overlay": "vein_steam",
    },
    "sad": {
        "eye_open_l": 1.12,
        "eye_open_r": 1.12,
        "eye_curve_l": -0.45,
        "eye_curve_r": -0.45,
        "pupil_y": 0.15,
        "pupil_size": 1.15,
        "brow_angle_l": -0.62,
        "brow_angle_r": 0.62,
        "brow_height_l": 0.25,
        "brow_height_r": 0.25,
        "mouth_curve": -0.78,
        "mouth_width": 0.75,
        "head_tilt": -0.06,
        "head_y": 0.06,
        "blush": 0.05,
        "tint": "#4da6ff",
        "tint_mix": 0.72,
        "overlay": "tear",
        "blink_rate": 0.65,
        "extra_gloss": 1.0,
    },
    "romantic": {
        "eye_shape": "heart",
        "eye_open_l": 1.05,
        "eye_open_r": 1.05,
        "pupil_size": 1.15,
        "brow_height_l": 0.25,
        "brow_height_r": 0.25,
        "mouth_curve": 0.68,
        "mouth_width": 0.9,
        "blush": 0.92,
        "head_tilt": 0.09,
        "tint": "#ff4fa3",
        "tint_mix": 0.82,
        "overlay": "hearts",
        "blink_rate": 0.6,
        "extra_gloss": 0.6,
    },
    "wink": {
        "eye_open_l": 1.05,
        "eye_open_r": 0.12,
        "eye_curve_r": 1.0,
        "brow_height_l": 0.35,
        "brow_height_r": -0.15,
        "mouth_curve": 0.72,
        "mouth_width": 0.95,
        "head_tilt": 0.10,
        "blush": 0.42,
        "tint": "#ff88cc",
        "tint_mix": 0.42,
        "overlay": "sparkle",
    },
    "surprised": {
        "eye_open_l": 1.28,
        "eye_open_r": 1.28,
        "pupil_size": 0.75,
        "brow_height_l": 0.85,
        "brow_height_r": 0.85,
        "mouth_curve": 0.0,
        "mouth_open": 0.9,
        "mouth_width": 0.45,
        "head_y": -0.10,
        "tint": "#ffdd55",
        "tint_mix": 0.45,
    },
    "confused": {
        "eye_open_l": 1.05,
        "eye_open_r": 0.82,
        "pupil_x": 0.35,
        "pupil_y": -0.25,
        "brow_height_l": 0.62,
        "brow_height_r": -0.32,
        "brow_angle_l": -0.25,
        "brow_angle_r": 0.35,
        "mouth_curve": -0.1,
        "mouth_wavy": 1.0,
        "mouth_width": 0.8,
        "head_tilt": 0.14,
        "tint": "#ffa64d",
        "tint_mix": 0.45,
        "overlay": "question",
    },
    "shy": {
        "eye_open_l": 0.88,
        "eye_open_r": 0.88,
        "pupil_x": 0.68,
        "pupil_y": 0.28,
        "brow_angle_l": -0.35,
        "brow_angle_r": 0.35,
        "mouth_curve": 0.45,
        "mouth_width": 0.6,
        "blush": 1.0,
        "head_tilt": -0.10,
        "tint": "#ff7aa8",
        "tint_mix": 0.60,
        "overlay": "sweat",
    },
    "smug": {
        "eye_open_l": 0.60,
        "eye_open_r": 0.60,
        "eye_squint_l": 0.35,
        "eye_squint_r": 0.35,
        "pupil_x": 0.35,
        "brow_height_l": 0.4,
        "brow_height_r": -0.15,
        "brow_angle_r": 0.3,
        "mouth_curve": 0.55,
        "mouth_width": 0.85,
        "head_tilt": -0.06,
        "tint": "#aa66ff",
        "tint_mix": 0.42,
    },
    "scared": {
        "eye_open_l": 1.25,
        "eye_open_r": 1.25,
        "pupil_size": 0.45,
        "brow_angle_l": -0.65,
        "brow_angle_r": 0.65,
        "brow_height_l": 0.65,
        "brow_height_r": 0.65,
        "mouth_curve": -0.4,
        "mouth_open": 0.45,
        "mouth_wavy": 0.9,
        "shake": 0.85,
        "tint": "#809fff",
        "tint_mix": 0.65,
        "overlay": "sweat",
    },
    "sleepy": {
        "eye_open_l": 0.32,
        "eye_open_r": 0.32,
        "pupil_y": 0.25,
        "brow_height_l": -0.25,
        "brow_height_r": -0.25,
        "mouth_curve": 0.05,
        "mouth_open": 0.12,
        "mouth_width": 0.45,
        "head_tilt": 0.06,
        "head_y": 0.05,
        "tint": "#6688cc",
        "tint_mix": 0.50,
        "overlay": "zzz",
        "blink_rate": 0.45,
    },
    "offline": {
        "eye_open_l": 0.45,
        "eye_open_r": 0.45,
        "mouth_curve": 0.0,
        "tint": "#8899aa",
        "tint_mix": 0.45,
    },
}
_PRESETS["compassion"] = dict(_PRESETS["sad"])
_PRESETS["love"] = dict(_PRESETS["romantic"])


class ChinnuFace(QWidget):
    """Expressive, organic vector robot face rendered in pure QPainter."""

    emotion_changed = pyqtSignal(str)

    def __init__(self, base_color: str = "#00e5ff", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setMinimumSize(140, 140)

        self._base_color = QColor(base_color)
        self._low_power = False
        self._paused = False

        # Precomputed unit vector paths
        self._heart_path = _build_heart_path()
        self._star_path = _build_star_path()
        self._drop_path = _build_drop_path()
        self._vein_path = _build_vein_path()

        # Emotion state machine
        self._base_state = "listening"
        self._active_emotion = "listening"
        self._active_intensity = 1.0
        self._hold_until = 0.0

        # Audio / activity tracking
        self._live_audio = 0.0
        self._last_activity = time.monotonic()
        self._start_t = time.monotonic()
        self._last_step_t = self._start_t

        # Wake-up animation (starts closed, opens & glances gently)
        self._wake_phase = 0.0  # 0..1 over first ~1.6s

        # Blinking state (organic irregular intervals)
        self._blink_amt = 0.0
        self._blinking = False
        self._blink_t = 0.0
        self._blink_dur = 0.12
        self._double_blink_pending = False
        self._next_blink_at = self._start_t + random.uniform(1.8, 3.6)

        # Idle saccade state
        self._saccade_x = 0.0
        self._saccade_y = 0.0
        self._next_saccade_at = self._start_t + random.uniform(0.9, 2.4)

        # Micro-expression flicker
        self._micro_smile = 0.0
        self._micro_brow = 0.0
        self._micro_until = 0.0

        # Mouse tracking / hover / click interaction
        self._hovered = False
        self._hover_since = 0.0
        self._cursor_nx = 0.0
        self._cursor_ny = 0.0

        # Floating overlay particles: [kind, x, y, vx, vy, life, max_life, size]
        self._fx: list[list] = []
        self._tear_y = 0.0

        # Critically damped springs for every continuous parameter
        self._sp: dict[str, _Spring] = {
            "eye_open_l": _Spring(0.05),
            "eye_open_r": _Spring(0.05),
            "eye_squint_l": _Spring(0.0),
            "eye_squint_r": _Spring(0.0),
            "eye_curve_l": _Spring(0.0),
            "eye_curve_r": 0.0 and _Spring(0.0) or _Spring(0.0),
            "pupil_x": _Spring(0.0),
            "pupil_y": _Spring(0.0),
            "pupil_size": _Spring(1.0),
            "brow_angle_l": _Spring(0.0),
            "brow_angle_r": _Spring(0.0),
            "brow_height_l": _Spring(0.0),
            "brow_height_r": _Spring(0.0),
            "mouth_curve": _Spring(0.2),
            "mouth_open": _Spring(0.0),
            "mouth_width": _Spring(0.85),
            "mouth_wavy": _Spring(0.0),
            "mouth_grit": _Spring(0.0),
            "blush": _Spring(0.1),
            "head_tilt": _Spring(0.0),
            "head_y": _Spring(0.0),
            "shake": _Spring(0.0),
            "tint_r": _Spring(float(self._base_color.red())),
            "tint_g": _Spring(float(self._base_color.green())),
            "tint_b": _Spring(float(self._base_color.blue())),
            "tint_mix": _Spring(0.0),
        }

        # 30 fps timer (33 ms)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._step)
        self._timer.start()

    # ── Public API ───────────────────────────────────────────────────────────

    def set_base_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._base_color = c

    def set_low_power(self, enabled: bool) -> None:
        self._low_power = bool(enabled)
        if self._low_power:
            self._fx.clear()
        self.update()

    def is_low_power(self) -> bool:
        return self._low_power

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if self._paused:
            self._timer.stop()
        else:
            self._last_step_t = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()

    def set_audio_level(self, level: float) -> None:
        try:
            lv = _clamp(float(level), 0.0, 1.0)
        except (TypeError, ValueError):
            return
        if lv > self._live_audio:
            self._live_audio = lv
        if lv > 0.06:
            self._note_activity()

    def set_app_state(self, state: str) -> None:
        st = (state or "").strip().upper()
        mapping = {
            "LISTENING": "listening",
            "THINKING": "thinking",
            "PROCESSING": "thinking",
            "SPEAKING": "speaking",
            "SLEEPING": "sleepy",
            "MUTED": "neutral",
            "OFFLINE": "offline",
            "INITIALISING": "neutral",
        }
        new_base = mapping.get(st, "listening")
        if new_base != self._base_state:
            self._base_state = new_base
            if st in ("LISTENING", "THINKING", "SPEAKING"):
                self._note_activity()
            if time.monotonic() >= self._hold_until:
                self._active_emotion = self._base_state
                self._active_intensity = 1.0

    def wake_up(self) -> None:
        """Called on any voice or text input: wakes from idle sleep immediately."""
        was_sleepy = (self._active_emotion == "sleepy")
        self._note_activity()
        if was_sleepy:
            self.set_emotion("surprised", intensity=0.55, hold_seconds=0.65)

    def trigger_micro_expression(self, kind: str = "smile") -> None:
        self._note_activity()
        now = time.monotonic()
        if kind == "question":
            self._micro_brow = 0.35
        else:
            self._micro_smile = 0.32
        self._micro_until = now + random.uniform(0.35, 0.55)

    def set_emotion(self, name: str, intensity: float = 1.0, hold_seconds: float = 4.0) -> None:
        key = (name or "neutral").strip().lower()
        if key not in _PRESETS:
            key = "neutral"
        inten = _clamp(float(intensity), 0.0, 1.0)
        hold = max(0.3, min(float(hold_seconds), 30.0))
        now = time.monotonic()

        # Priority guard: higher-priority active holds are not overwritten by lower ones
        if now < self._hold_until:
            cur_p = EMOTION_PRIORITY.get(self._active_emotion, 1)
            new_p = EMOTION_PRIORITY.get(key, 1)
            if new_p < cur_p:
                return

        self._active_emotion = key
        self._active_intensity = inten
        self._hold_until = now + hold
        if key != "sleepy":
            self._last_activity = now
        if key in ("sad", "compassion"):
            self._tear_y = 0.0
        self.emotion_changed.emit(key)

    def current_emotion(self) -> str:
        return self._active_emotion

    # ── Events & Interaction ─────────────────────────────────────────────────

    def _note_activity(self) -> None:
        self._last_activity = time.monotonic()

    def hideEvent(self, event) -> None:
        self.set_paused(True)
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        self.set_paused(False)
        super().showEvent(event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._hover_since = time.monotonic()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._cursor_nx = 0.0
        self._cursor_ny = 0.0
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        pos = event.position()
        self._cursor_nx = _clamp((pos.x() - w / 2.0) / (w / 2.0), -1.0, 1.0)
        self._cursor_ny = _clamp((pos.y() - h / 2.0) / (h / 2.0), -1.0, 1.0)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._note_activity()
            if random.random() < 0.6:
                self.set_emotion("laughing", intensity=0.85, hold_seconds=2.2)
            else:
                self.set_emotion("surprised", intensity=0.9, hold_seconds=1.6)
        super().mousePressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #071224; color: #e8fbff; border: 1px solid #1c7399; padding: 4px; }"
            "QMenu::item { padding: 4px 14px; border-radius: 4px; }"
            "QMenu::item:selected { background: #002336; color: #00e5ff; }"
        )
        for emo in CANONICAL_EMOTIONS:
            act = menu.addAction(emo.capitalize())
            act.triggered.connect(lambda _chk=False, e=emo: self.set_emotion(e, 1.0, 5.0))
        menu.exec(event.globalPos())

    # ── Animation Loop ───────────────────────────────────────────────────────

    def _resolved_preset(self) -> dict:
        emo = self._active_emotion
        inten = self._active_intensity
        raw = _PRESETS.get(emo, {})
        base = dict(_NEUTRAL_BASE)
        if emo == "neutral":
            return base

        # Interpolate numeric parameters between neutral and target preset by intensity
        for k, v in raw.items():
            if isinstance(v, (int, float)) and k in base and isinstance(base[k], (int, float)):
                base[k] = base[k] + (v - base[k]) * inten
            else:
                base[k] = v
        return base

    def _step(self) -> None:
        win = self.window()
        if self._paused or (win is not None and win.isMinimized()):
            return

        now = time.monotonic()
        dt = min(0.08, max(0.008, now - self._last_step_t))
        self._last_step_t = now

        # Audio decay
        self._live_audio *= math.exp(-dt * 12.0)

        # Wake-up opening curve over first 1.6s
        elapsed_start = now - self._start_t
        if elapsed_start < 1.6:
            self._wake_phase = elapsed_start / 1.6
        else:
            self._wake_phase = 1.0

        # Auto-expire timed emotion hold -> return to base state
        if now >= self._hold_until:
            if (now - self._last_activity) > 120.0 and self._base_state in ("listening", "neutral"):
                if self._active_emotion != "sleepy":
                    self._active_emotion = "sleepy"
                    self._active_intensity = 0.9
            elif self._active_emotion != self._base_state:
                self._active_emotion = self._base_state
                self._active_intensity = 1.0

        preset = self._resolved_preset()

        # Random organic blinking (2-6s, occasional double blink, ~120ms)
        blink_rate = max(0.25, float(preset.get("blink_rate", 1.0)))
        if not self._blinking and now >= self._next_blink_at:
            self._blinking = True
            self._blink_t = 0.0
            self._blink_dur = random.uniform(0.105, 0.140)
            self._double_blink_pending = (not self._double_blink_pending and random.random() < 0.22)
        if self._blinking:
            self._blink_t += dt
            half = self._blink_dur * 0.5
            if self._blink_t <= half:
                self._blink_amt = _clamp(self._blink_t / half, 0.0, 1.0)
            elif self._blink_t <= self._blink_dur:
                self._blink_amt = _clamp(1.0 - (self._blink_t - half) / half, 0.0, 1.0)
            else:
                self._blink_amt = 0.0
                self._blinking = False
                if self._double_blink_pending:
                    self._next_blink_at = now + random.uniform(0.08, 0.16)
                else:
                    self._next_blink_at = now + random.uniform(2.0, 6.0) / blink_rate
        else:
            self._blink_amt = 0.0

        # Idle saccades
        if now >= self._next_saccade_at:
            self._saccade_x = random.uniform(-0.24, 0.24)
            self._saccade_y = random.uniform(-0.16, 0.16)
            self._next_saccade_at = now + random.uniform(1.1, 3.4)

        # Micro-expression expiry
        if now > self._micro_until:
            self._micro_smile = 0.0
            self._micro_brow = 0.0

        # Target computation with organic behaviors layered on top
        target_eye_l = preset["eye_open_l"]
        target_eye_r = preset["eye_open_r"]
        target_px = preset["pupil_x"]
        target_py = preset["pupil_y"]
        target_mouth_open = preset["mouth_open"]
        target_mouth_curve = preset["mouth_curve"] + self._micro_smile
        target_brow_hl = preset["brow_height_l"] + self._micro_brow
        target_brow_hr = preset["brow_height_r"] + self._micro_brow
        target_tilt = preset["head_tilt"]

        # Wake-up sequence (0..1.6s)
        if self._wake_phase < 1.0:
            if self._wake_phase < 0.35:
                target_eye_l *= 0.12
                target_eye_r *= 0.12
            elif self._wake_phase < 0.7:
                target_px = -0.35
            else:
                target_px = 0.25

        # Idle look & hover behavior
        is_idle_like = self._active_emotion in ("neutral", "listening")
        if is_idle_like:
            if self._hovered:
                target_px += self._cursor_nx * 0.65
                target_py += self._cursor_ny * 0.55
                if (now - self._hover_since) > 1.6:
                    target_mouth_curve += 0.35
            else:
                target_px += self._saccade_x
                target_py += self._saccade_y

        # Listening mic pupil reaction & gentle head sway
        if self._active_emotion == "listening":
            target_tilt += math.sin(now * 1.1) * 0.03
            if self._live_audio > 0.05:
                target_eye_l += self._live_audio * 0.12
                target_eye_r += self._live_audio * 0.12
                target_py -= self._live_audio * 0.15

        # Speaking lip-sync from speaker output RMS
        if self._active_emotion == "speaking" or (self._base_state == "speaking" and self._live_audio > 0.04):
            rms = self._live_audio
            syllable = 0.7 + 0.3 * math.sin(now * 19.0)
            target_mouth_open = max(target_mouth_open, _clamp(rms * 1.45 * syllable, 0.0, 0.95))
            if rms > 0.45:
                target_eye_l -= 0.10
                target_eye_r -= 0.10

        # Heartbeat pulse on romantic/love pupils
        target_pupil_sz = preset["pupil_size"]
        if preset["eye_shape"] == "heart":
            hb = (now * 1.35) % 1.0
            pulse = 0.16 if (hb < 0.14 or (0.22 < hb < 0.34)) else 0.0
            target_pupil_sz += pulse

        # Tint color target
        tint_hex = preset.get("tint")
        tint_col = QColor(tint_hex) if tint_hex else self._base_color
        tint_mix = float(preset.get("tint_mix", 0.0))

        targets = {
            "eye_open_l": target_eye_l,
            "eye_open_r": target_eye_r,
            "eye_squint_l": preset["eye_squint_l"],
            "eye_squint_r": preset["eye_squint_r"],
            "eye_curve_l": preset["eye_curve_l"],
            "eye_curve_r": preset["eye_curve_r"],
            "pupil_x": _clamp(target_px, -0.85, 0.85),
            "pupil_y": _clamp(target_py, -0.75, 0.75),
            "pupil_size": target_pupil_sz,
            "brow_angle_l": preset["brow_angle_l"],
            "brow_angle_r": preset["brow_angle_r"],
            "brow_height_l": target_brow_hl,
            "brow_height_r": target_brow_hr,
            "mouth_curve": _clamp(target_mouth_curve, -1.0, 1.0),
            "mouth_open": _clamp(target_mouth_open, 0.0, 1.0),
            "mouth_width": preset["mouth_width"],
            "mouth_wavy": preset["mouth_wavy"],
            "mouth_grit": preset["mouth_grit"],
            "blush": preset["blush"],
            "head_tilt": target_tilt,
            "head_y": preset["head_y"],
            "shake": preset["shake"],
            "tint_r": float(tint_col.red()),
            "tint_g": float(tint_col.green()),
            "tint_b": float(tint_col.blue()),
            "tint_mix": tint_mix,
        }

        # Step critically damped springs (~250ms, faster for mouth lip-sync)
        for k, tgt in targets.items():
            omega = 28.0 if k == "mouth_open" else 16.0
            self._sp[k].step(tgt, dt, omega=omega)

        # Rolling tear animation
        overlay = preset.get("overlay", "none")
        if overlay == "tear":
            self._tear_y = (self._tear_y + dt * 0.45) % 1.0

        # Overlay particles (disabled in low-power mode)
        if not self._low_power:
            self._step_fx(dt, overlay, self._active_intensity)
        elif self._fx:
            self._fx.clear()

        self.update()

    def _step_fx(self, dt: float, overlay: str, inten: float) -> None:
        for item in self._fx:
            item[1] += item[3] * dt
            item[2] += item[4] * dt
            item[5] += dt
        self._fx = [it for it in self._fx if it[5] < it[6]]

        if len(self._fx) >= 12:
            return

        if overlay == "hearts" and random.random() < 0.14 * inten:
            self._fx.append(["heart", random.uniform(-0.55, 0.55), 0.15, random.uniform(-0.08, 0.08), -0.45, 0.0, 1.4, random.uniform(0.06, 0.11)])
        elif overlay == "zzz" and random.random() < 0.06:
            self._fx.append(["z", 0.35, -0.25, 0.14, -0.32, 0.0, 1.8, random.uniform(0.09, 0.14)])
        elif overlay == "vein_steam" and inten > 0.65 and random.random() < 0.16 * inten:
            side = random.choice((-1, 1))
            self._fx.append(["steam", side * 0.55, -0.38, side * 0.22, -0.38, 0.0, 0.9, random.uniform(0.08, 0.14)])
        elif overlay == "sparkle" and random.random() < 0.10:
            self._fx.append(["sparkle", random.uniform(-0.65, 0.65), random.uniform(-0.55, 0.1), 0.0, -0.1, 0.0, 0.9, random.uniform(0.05, 0.09)])

    # ── QPainter Rendering ───────────────────────────────────────────────────

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        W, H = self.width(), self.height()
        cx, cy = W / 2.0, H / 2.0
        R = min(W, H) * 0.48
        if R < 16:
            p.end()
            return

        now = time.monotonic()
        preset = self._resolved_preset()
        overlay = preset.get("overlay", "none")

        # Blended glow color = base theme hue + active emotion tint
        tint_col = QColor(
            int(_clamp(self._sp["tint_r"].val, 0, 255)),
            int(_clamp(self._sp["tint_g"].val, 0, 255)),
            int(_clamp(self._sp["tint_b"].val, 0, 255)),
        )
        glow_col = _lerp_color(self._base_color, tint_col, self._sp["tint_mix"].val)

        # Subtle breathing (~1%) & shake
        breath = 1.0 + 0.012 * math.sin(now * 2.1)
        shake_amt = self._sp["shake"].val
        sx = math.sin(now * 47.0) * shake_amt * R * 0.035 if shake_amt > 0.02 else 0.0
        sy = math.cos(now * 53.0) * shake_amt * R * 0.025 if shake_amt > 0.02 else 0.0

        p.save()
        p.translate(cx + sx, cy + sy + self._sp["head_y"].val * R * 0.18)
        p.rotate(math.degrees(self._sp["head_tilt"].val))
        p.scale(breath, breath)

        # ── 1. Dark glass "screen" disc + rim glow ───────────────────────────
        if not self._low_power:
            halo = QRadialGradient(0, 0, R * 1.18)
            halo.setColorAt(0.6, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 45))
            halo.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(0, 0), R * 1.18, R * 1.18)

        disc_grad = QRadialGradient(-R * 0.18, -R * 0.25, R * 1.1)
        disc_grad.setColorAt(0.0, QColor(14, 28, 46, 245))
        disc_grad.setColorAt(0.75, QColor(4, 10, 20, 250))
        disc_grad.setColorAt(1.0, QColor(2, 6, 12, 255))
        p.setBrush(QBrush(disc_grad))
        p.setPen(QPen(glow_col, max(1.8, R * 0.028)))
        p.drawEllipse(QPointF(0, 0), R, R)

        # Subtle glass reflection arc at top
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 32), max(1.2, R * 0.015), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(-R * 0.84, -R * 0.84, R * 1.68, R * 1.68), 48 * 16, 84 * 16)

        # Clip inner features inside screen disc
        clip_path = QPainterPath()
        clip_path.addEllipse(QPointF(0, 0), R * 0.96, R * 0.96)
        p.setClipPath(clip_path)

        # ── 2. Blush cheeks ───────────────────────────────────────────────────
        blush_a = int(_clamp(self._sp["blush"].val, 0.0, 1.0) * 125)
        if blush_a > 4:
            blush_col = QColor(255, 95, 145, blush_a) if preset["tint"] == "#ff4fa3" or self._active_emotion in ("shy", "romantic") else QColor(255, 110, 135, blush_a)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(blush_col))
            for s in (-1, 1):
                p.drawEllipse(QPointF(s * R * 0.48, R * 0.16), R * 0.16, R * 0.085)

        # ── 3. Eyes (with eyelids, curve, heart/star pupil, highlights) ──────
        eye_y = -R * 0.10
        eye_dx = R * 0.34
        eye_r = R * 0.175
        eye_shape = preset.get("eye_shape", "round")
        extra_gloss = float(preset.get("extra_gloss", 0.0))

        self._draw_eye(
            p, -eye_dx, eye_y, eye_r, glow_col,
            open_amt=self._sp["eye_open_l"].val * (1.0 - self._blink_amt * 0.92),
            squint=self._sp["eye_squint_l"].val,
            curve=self._sp["eye_curve_l"].val,
            eye_shape=eye_shape,
            px=self._sp["pupil_x"].val,
            py=self._sp["pupil_y"].val,
            psize=self._sp["pupil_size"].val,
            extra_gloss=extra_gloss,
        )
        self._draw_eye(
            p, eye_dx, eye_y, eye_r, glow_col,
            open_amt=self._sp["eye_open_r"].val * (1.0 - self._blink_amt * 0.92),
            squint=self._sp["eye_squint_r"].val,
            curve=self._sp["eye_curve_r"].val,
            eye_shape=eye_shape,
            px=self._sp["pupil_x"].val,
            py=self._sp["pupil_y"].val,
            psize=self._sp["pupil_size"].val,
            extra_gloss=extra_gloss,
        )

        # ── 4. Eyebrows ──────────────────────────────────────────────────────
        brow_base_y = eye_y - eye_r * 1.32
        brow_w = eye_r * 1.25
        brow_pen = QPen(glow_col.lighter(125), max(2.2, R * 0.042), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(brow_pen)
        for s, ang, h_off in (
            (-1, self._sp["brow_angle_l"].val, self._sp["brow_height_l"].val),
            (1, self._sp["brow_angle_r"].val, self._sp["brow_height_r"].val),
        ):
            bx = s * eye_dx
            by = brow_base_y - h_off * R * 0.12
            dy = math.sin(ang) * brow_w * 0.42
            dx = math.cos(ang) * brow_w * 0.5
            p.drawLine(QPointF(bx - dx, by - dy), QPointF(bx + dx, by + dy))

        # ── 5. Mouth (bezier curve, open O/laugh, wavy, grit teeth) ──────────
        self._draw_mouth(p, R, glow_col)

        # ── 6. Static & Animated Overlays ────────────────────────────────────
        self._draw_overlays(p, R, now, glow_col, overlay, eye_dx, eye_y, eye_r)

        p.restore()
        p.end()

    def _draw_eye(
        self,
        p: QPainter,
        ex: float,
        ey: float,
        er: float,
        glow_col: QColor,
        open_amt: float,
        squint: float,
        curve: float,
        eye_shape: str,
        px: float,
        py: float,
        psize: float,
        extra_gloss: float,
    ) -> None:
        open_c = _clamp(open_amt, 0.04, 1.35)

        # Happy/wink upward arc eye
        if curve > 0.55 and open_c < 0.78:
            p.setBrush(Qt.BrushStyle.NoBrush)
            arc_pen = QPen(QColor(235, 250, 255), max(2.4, er * 0.24), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            arc_path = QPainterPath()
            arc_path.moveTo(ex - er * 0.95, ey + er * 0.18)
            arc_path.quadTo(ex, ey - er * 0.85, ex + er * 0.95, ey + er * 0.18)
            p.drawPath(arc_path)
            return

        # Rounded screen-eye socket
        eh = er * (0.95 if open_c >= 1.0 else max(0.10, open_c * 0.95))
        ew = er * 0.92

        if not self._low_power:
            eg = QRadialGradient(ex, ey, er * 1.4)
            eg.setColorAt(0.2, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 80))
            eg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(eg))
            p.drawEllipse(QPointF(ex, ey), er * 1.4, er * 1.4)

        eye_rect = QRectF(ex - ew, ey - eh, ew * 2.0, eh * 2.0)
        p.setPen(QPen(glow_col, max(1.4, er * 0.09)))
        p.setBrush(QBrush(QColor(225, 248, 255)))
        p.drawRoundedRect(eye_rect, ew * 0.55, ew * 0.55)

        # Clip pupil & eyelids inside the eye socket
        p.save()
        eye_clip = QPainterPath()
        eye_clip.addRoundedRect(eye_rect, ew * 0.55, ew * 0.55)
        p.setClipPath(eye_clip)

        # Pupil (round, heart, or star)
        pux = ex + px * ew * 0.42
        puy = ey + py * eh * 0.42
        pr = er * 0.46 * _clamp(psize, 0.35, 1.35)
        pupil_col = QColor(255, 55, 130) if eye_shape == "heart" else QColor(12, 26, 46)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(pupil_col))

        if eye_shape == "heart":
            p.save()
            p.translate(pux, puy)
            p.scale(pr * 1.15, pr * 1.15)
            p.drawPath(self._heart_path)
            p.restore()
        elif eye_shape == "star":
            p.save()
            p.translate(pux, puy)
            p.scale(pr * 1.1, pr * 1.1)
            p.drawPath(self._star_path)
            p.restore()
        else:
            # Iris glow ring + dark pupil
            p.setBrush(QBrush(glow_col.darker(115)))
            p.drawEllipse(QPointF(pux, puy), pr * 1.18, pr * 1.18)
            p.setBrush(QBrush(pupil_col))
            p.drawEllipse(QPointF(pux, puy), pr * 0.72, pr * 0.72)

        # Specular highlights (extra glossy for sad/compassion)
        p.setBrush(QBrush(QColor(255, 255, 255, 240)))
        p.drawEllipse(QPointF(pux - pr * 0.38, puy - pr * 0.38), pr * 0.28, pr * 0.28)
        if extra_gloss > 0.25:
            p.setBrush(QBrush(QColor(255, 255, 255, int(200 * _clamp(extra_gloss, 0.0, 1.0)))))
            p.drawEllipse(QPointF(pux + pr * 0.35, puy + pr * 0.32), pr * 0.18, pr * 0.18)
            p.drawEllipse(QPointF(pux - pr * 0.1, puy + pr * 0.45), pr * 0.12, pr * 0.12)

        # Top & bottom eyelid masks (angry flat lid, smug half-lid, sad droop)
        lid_col = QColor(6, 14, 26, 250)
        p.setBrush(QBrush(lid_col))
        if squint > 0.05:
            lid_h = eh * squint * 0.75
            p.drawRect(QRectF(ex - ew - 2, ey - eh - 2, ew * 2 + 4, lid_h + 2))
        if curve < -0.15:
            # Drooping outer corner lid
            droop_h = eh * abs(curve) * 0.45
            p.drawRect(QRectF(ex - ew - 2, ey - eh - 2, ew * 2 + 4, droop_h))

        p.restore()

    def _draw_mouth(self, p: QPainter, R: float, glow_col: QColor) -> None:
        my = R * 0.34
        mw = R * 0.26 * _clamp(self._sp["mouth_width"].val, 0.35, 1.35)
        mcurve = self._sp["mouth_curve"].val
        mopen = self._sp["mouth_open"].val
        mwavy = self._sp["mouth_wavy"].val
        mgrit = self._sp["mouth_grit"].val

        pen = QPen(QColor(232, 251, 255), max(2.2, R * 0.036), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)

        # Grit teeth (angry)
        if mgrit > 0.45:
            gh = R * 0.11
            gr_rect = QRectF(-mw * 0.95, my - gh * 0.5, mw * 1.9, gh)
            p.setBrush(QBrush(QColor(235, 245, 255)))
            p.setPen(QPen(glow_col, max(1.6, R * 0.024)))
            p.drawRoundedRect(gr_rect, gh * 0.4, gh * 0.4)
            p.setPen(QPen(QColor(20, 30, 48), max(1.2, R * 0.015)))
            for tx in (-0.5, 0.0, 0.5):
                p.drawLine(QPointF(mw * tx, my - gh * 0.45), QPointF(mw * tx, my + gh * 0.45))
            return

        # Wavy mouth (confused / scared)
        if mwavy > 0.4:
            wp = QPainterPath()
            wp.moveTo(-mw, my)
            wp.cubicTo(-mw * 0.45, my - R * 0.06, -mw * 0.15, my + R * 0.06, 0.0, my)
            wp.cubicTo(mw * 0.15, my - R * 0.06, mw * 0.45, my + R * 0.06, mw, my)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(wp)
            return

        # Open mouth (speaking, surprised "O", laughing)
        if mopen > 0.12:
            oh = R * 0.22 * _clamp(mopen, 0.1, 1.0)
            mp = QPainterPath()
            if mcurve > 0.35:
                # D-shaped happy open smile
                mp.moveTo(-mw, my - oh * 0.2)
                mp.quadTo(0.0, my - oh * 0.3, mw, my - oh * 0.2)
                mp.quadTo(0.0, my + oh * 1.25, -mw, my - oh * 0.2)
                mp.closeSubpath()
            else:
                # Rounded speaking / surprised O
                mp.addEllipse(QPointF(0.0, my), mw * 0.72, oh * 0.75)
            p.setBrush(QBrush(QColor(18, 8, 28)))
            p.setPen(QPen(glow_col, max(1.8, R * 0.028)))
            p.drawPath(mp)
            return

        # Closed bezier smile / frown
        ctrl_y = my + mcurve * R * 0.18
        mp = QPainterPath()
        mp.moveTo(-mw, my - mcurve * R * 0.04)
        mp.quadTo(0.0, ctrl_y, mw, my - mcurve * R * 0.04)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(mp)

    def _draw_overlays(
        self,
        p: QPainter,
        R: float,
        now: float,
        glow_col: QColor,
        overlay: str,
        eye_dx: float,
        eye_y: float,
        eye_r: float,
    ) -> None:
        # Forehead anger vein
        if "vein" in overlay:
            p.save()
            p.translate(R * 0.48, -R * 0.52)
            p.scale(R * 0.11, R * 0.11)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 65, 85), 0.32, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(self._vein_path)
            p.restore()

        # Rolling tear drop (sad/compassion)
        if overlay == "tear":
            ty = eye_y + eye_r * 0.8 + self._tear_y * R * 0.35
            p.save()
            p.translate(-eye_dx - eye_r * 0.35, ty)
            p.scale(R * 0.055, R * 0.075)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(135, 215, 255, 220)))
            p.drawPath(self._drop_path)
            p.restore()

        # Laughing joy tears at outer corners
        if overlay == "tears":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(135, 225, 255, 230)))
            for s in (-1, 1):
                p.save()
                p.translate(s * (eye_dx + eye_r * 0.95), eye_y + eye_r * 0.35)
                p.rotate(s * -35)
                p.scale(R * 0.055, R * 0.075)
                p.drawPath(self._drop_path)
                p.restore()

        # Sweat drop (shy / scared)
        if overlay == "sweat":
            p.save()
            p.translate(R * 0.56, -R * 0.36 + 4.0 * math.sin(now * 4.0))
            p.scale(R * 0.06, R * 0.085)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(145, 225, 255, 225)))
            p.drawPath(self._drop_path)
            p.restore()

        # Thinking "..." dots
        if overlay == "dots":
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(3):
                bob = math.sin(now * 5.0 - i * 0.9) * R * 0.03
                p.setBrush(QBrush(QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 210)))
                p.drawEllipse(QPointF(R * (0.42 + i * 0.11), -R * 0.55 + bob), R * 0.032, R * 0.032)

        # Confused "?"
        if overlay == "question":
            p.setPen(QPen(glow_col.lighter(130), 1))
            f = p.font()
            f.setFamily("Segoe UI")
            f.setBold(True)
            f.setPixelSize(max(12, int(R * 0.28)))
            p.setFont(f)
            bob = math.sin(now * 3.5) * R * 0.04
            p.drawText(QRectF(R * 0.36, -R * 0.72 + bob, R * 0.35, R * 0.35), Qt.AlignmentFlag.AlignCenter, "?")

        # Floating FX particles (hearts, Zz, steam, sparkles)
        for kind, fx, fy, _vx, _vy, life, max_l, sz in self._fx:
            alpha = int(230 * (1.0 - life / max_l))
            if alpha <= 0:
                continue
            px, py = fx * R, fy * R
            if kind == "heart":
                p.save()
                p.translate(px, py)
                p.scale(sz * R, sz * R)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 85, 165, alpha)))
                p.drawPath(self._heart_path)
                p.restore()
            elif kind == "sparkle":
                p.save()
                p.translate(px, py)
                p.scale(sz * R, sz * R)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 245, 160, alpha)))
                p.drawPath(self._star_path)
                p.restore()
            elif kind == "steam":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 120, 120, alpha // 2)))
                p.drawEllipse(QPointF(px, py), sz * R * 0.7, sz * R * 0.7)
            elif kind == "z":
                p.setPen(QPen(QColor(175, 215, 255, alpha), 1))
                f = p.font()
                f.setFamily("Segoe UI")
                f.setBold(True)
                f.setPixelSize(max(10, int(sz * R * 1.4)))
                p.setFont(f)
                p.drawText(QPointF(px, py), "Z")
