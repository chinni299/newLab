"""
ui/floating.py — Small, always-on-top, draggable companion FloatingFaceWidget.
Shows ChinnuFace in a screen corner while the user works; click or say "Chinnu"
to expand back to the full HUD.
"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QContextMenuEvent, QFont, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel, QMenu, QVBoxLayout, QWidget

from ui.face import ChinnuFace


class FloatingFaceWidget(QWidget):
    expand_requested = pyqtSignal()
    toggle_mic_requested = pyqtSignal()
    toggle_wake_requested = pyqtSignal()
    exit_requested = pyqtSignal()

    def __init__(self, base_color: str = "#00e5ff", parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(136, 158)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)

        self.face = ChinnuFace(base_color=base_color, parent=self)
        self.face.setFixedSize(120, 120)
        lay.addWidget(self.face, alignment=Qt.AlignmentFlag.AlignCenter)

        self.status_lbl = QLabel("SAY CHINNU")
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_lbl.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.status_lbl.setStyleSheet(
            "background: rgba(5, 13, 26, 225); color: #00e5ff; "
            "border: 1px solid #1c7399; border-radius: 9px; padding: 2px 8px;"
        )
        lay.addWidget(self.status_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        self._drag_origin: QPoint | None = None
        self._press_global: QPoint | None = None
        self._positioned = False

    def position_in_corner(self) -> None:
        if self._positioned:
            return
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.right() - self.width() - 22, geo.bottom() - self.height() - 22)
        self._positioned = True

    def set_status_text(self, state: str, muted: bool = False) -> None:
        st = (state or "").upper()
        if muted:
            txt, col = "MUTED", "#ff3366"
        elif st == "SLEEPING":
            txt, col = "SAY CHINNU", "#00e5ff"
        elif st == "SPEAKING":
            txt, col = "SPEAKING", "#ff7b00"
        elif st in ("THINKING", "PROCESSING"):
            txt, col = "THINKING", "#ffd000"
        elif st == "OFFLINE":
            txt, col = "OFFLINE", "#8899aa"
        else:
            txt, col = "LISTENING", "#00ff9d"
        self.status_lbl.setText(txt)
        self.status_lbl.setStyleSheet(
            f"background: rgba(5, 13, 26, 225); color: {col}; "
            f"border: 1px solid {col}; border-radius: 9px; padding: 2px 8px;"
        )
        self.face.set_app_state("MUTED" if muted else st)

    def showEvent(self, event) -> None:
        self.position_in_corner()
        self.face.set_paused(False)
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self.face.set_paused(True)
        super().hideEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._drag_origin = self._press_global - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            dist = (event.globalPosition().toPoint() - self._press_global).manhattanLength()
            self._drag_origin = None
            self._press_global = None
            if dist < 6:
                self.expand_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #071224; color: #e8fbff; border: 1px solid #1c7399; padding: 4px; }"
            "QMenu::item { padding: 4px 14px; border-radius: 4px; }"
            "QMenu::item:selected { background: #002336; color: #00e5ff; }"
        )
        menu.addAction("Expand HUD", self.expand_requested.emit)
        menu.addAction("Wake / Sleep", self.toggle_wake_requested.emit)
        menu.addAction("Toggle Mic", self.toggle_mic_requested.emit)
        menu.addSeparator()
        menu.addAction("Exit C.H.I.N.N.U OS", self.exit_requested.emit)
        menu.exec(event.globalPos())
