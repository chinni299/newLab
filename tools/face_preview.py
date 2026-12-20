"""
tools/face_preview.py — Standalone preview window for ChinnuFace.

Controls:
  - Keys 1..9, 0, S, M, C, L, T : trigger emotions
  - Dropdown                     : pick any emotion
  - Audio Slider                 : simulate live speaker/mic RMS (0.0 - 1.0)
  - Low-power checkbox           : toggle particles / halo blur
  - Right-click face             : context menu with all emotions
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.face import CANONICAL_EMOTIONS, ChinnuFace


_KEY_MAP = {
    Qt.Key.Key_1: "neutral",
    Qt.Key.Key_2: "happy",
    Qt.Key.Key_3: "laughing",
    Qt.Key.Key_4: "angry",
    Qt.Key.Key_5: "sad",
    Qt.Key.Key_6: "romantic",
    Qt.Key.Key_7: "wink",
    Qt.Key.Key_8: "surprised",
    Qt.Key.Key_9: "confused",
    Qt.Key.Key_0: "sleepy",
    Qt.Key.Key_S: "shy",
    Qt.Key.Key_M: "smug",
    Qt.Key.Key_C: "scared",
    Qt.Key.Key_L: "listening",
    Qt.Key.Key_T: "thinking",
}


class FacePreviewWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("C.H.I.N.N.U OS — ChinnuFace Preview")
        self.resize(440, 500)
        self.setStyleSheet("background: #02060d; color: #e8fbff;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        self.face = ChinnuFace(base_color="#00e5ff", parent=self)
        self.face.setMinimumSize(320, 320)
        lay.addWidget(self.face, stretch=1, alignment=Qt.AlignmentFlag.AlignCenter)

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel("Emotion:"))
        self.combo = QComboBox()
        self.combo.addItems(CANONICAL_EMOTIONS)
        self.combo.setStyleSheet(
            "QComboBox { background: #071224; color: #e8fbff; border: 1px solid #1c7399; padding: 4px 8px; border-radius: 6px; }"
        )
        self.combo.currentTextChanged.connect(self._on_pick)
        ctrl_row.addWidget(self.combo, stretch=1)

        self.lp_chk = QCheckBox("Low-power")
        self.lp_chk.toggled.connect(self.face.set_low_power)
        ctrl_row.addWidget(self.lp_chk)
        lay.addLayout(ctrl_row)

        audio_row = QHBoxLayout()
        audio_row.addWidget(QLabel("Audio RMS:"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.valueChanged.connect(self._on_slider)
        audio_row.addWidget(self.slider, stretch=1)
        self.rms_lbl = QLabel("0.00")
        audio_row.addWidget(self.rms_lbl)
        lay.addLayout(audio_row)

        hint = QLabel("Keys 1-9 (0=sleepy, S=shy, M=smug, C=scared) · Right-click face for menu")
        hint.setStyleSheet("color: #70cce0; font-size: 11px;")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(hint)

        self._audio_tmr = QTimer(self)
        self._audio_tmr.setInterval(40)
        self._audio_tmr.timeout.connect(self._push_audio)
        self._audio_tmr.start()

    def _on_pick(self, name: str) -> None:
        if name == "speaking":
            self.face.set_app_state("SPEAKING")
        self.face.set_emotion(name, 1.0, 6.0)

    def _on_slider(self, val: int) -> None:
        rms = val / 100.0
        self.rms_lbl.setText(f"{rms:.2f}")
        if rms > 0.05:
            self.face.set_app_state("SPEAKING")

    def _push_audio(self) -> None:
        rms = self.slider.value() / 100.0
        if rms > 0.01:
            self.face.set_audio_level(rms)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        emo = _KEY_MAP.get(event.key())
        if emo:
            self.combo.setCurrentText(emo)
            self.face.set_emotion(emo, 1.0, 6.0)
            return
        super().keyPressEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    win = FacePreviewWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
