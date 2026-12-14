"""
splash.py
=========

Pantalla de inicio: logos, lo que se va cargando (cada paso con su estado) y una barra de avance. Se cierra cuando
la pantalla principal ya tiene los datos. Un paso que falla se marca con ⚠ y la app sigue.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout,
                               QWidget)

from . import __version__, error_log
from .about_dialog import APP_LOGO, AUTHOR_LOGO, logo_label
from .i18n import tr

SKIP_AFTER_MS = 8000           # si la lectura tarda más, se ofrece abrir sin esperar

PENDING, RUNNING, DONE, FAILED = "○", "▸", "✓", "⚠"


def step_texts() -> dict:
    return {"settings": tr("Ajustes, idioma y apariencia", "Settings, language and appearance"),
            "catalogs": tr("Catálogos de filtros, cámaras y telescopios / lentes",
                           "Filter, camera and telescope / lens catalogs"),
            "window": tr("Pantalla principal, carpetas y respaldos de la librería",
                         "Main screen, library folders and backups"),
            "scan": tr("Lectura de la librería", "Reading the library")}


class Splash(QWidget):
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self._finished = False
        self.setFixedWidth(520)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("panel")
        outer.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(24, 20, 24, 16)

        head = QHBoxLayout()
        head.addWidget(logo_label(APP_LOGO, 56))
        title = QLabel("Astro Library")
        title.setStyleSheet("font-size: 22px; font-weight: 700; background: transparent;")
        head.addWidget(title)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addSpacing(8)

        self.states: dict = {}
        self.labels: dict = {}
        for key, text in step_texts().items():
            label = QLabel()
            label.setStyleSheet("background: transparent;")
            lay.addWidget(label)
            self.labels[key] = label
            self._set(key, PENDING, text)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        lay.addSpacing(6)
        lay.addWidget(self.bar)
        self.detail = QLabel(" ")
        self.detail.setObjectName("muted")
        self.detail.setStyleSheet("background: transparent;")
        lay.addWidget(self.detail)

        self.skip = QPushButton(tr("Abrir sin esperar", "Open without waiting"))
        self.skip.setToolTip(tr("La lectura sigue en la pantalla principal.",
                                "Reading continues on the main screen."))
        self.skip.hide()
        lay.addWidget(self.skip, 0, Qt.AlignRight)

        foot = QHBoxLayout()
        version = QLabel(tr("Versión {v}", "Version {v}", v=__version__))
        version.setObjectName("muted")
        version.setStyleSheet("background: transparent;")
        foot.addWidget(version, 0, Qt.AlignBottom)
        foot.addStretch(1)
        foot.addWidget(logo_label(AUTHOR_LOGO, 120, adapt=True))
        lay.addLayout(foot)

    def _set(self, key: str, state: str, text: str = "") -> None:
        self.states[key] = state
        self.labels[key].setText(f"{state}  {text or step_texts()[key]}")

    @staticmethod
    def _paint() -> None:
        """Pinta sin atender al usuario: los pasos síncronos no devuelven el control al bucle de eventos."""
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

    def begin(self, key: str) -> None:
        self._set(key, RUNNING)
        self._paint()

    def done(self, key: str, ok: bool = True) -> None:
        self._set(key, DONE if ok else FAILED)
        self._paint()

    def run(self, key: str, action: Callable) -> bool:
        """Ejecuta un paso; si falla se anota en el registro de errores y se sigue."""
        self.begin(key)
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - el arranque no se detiene por un paso
            error_log.write(f"{key}: {type(exc).__name__}: {exc}")
            self.done(key, False)
            self.detail.setText(str(exc)[:120])
            self._paint()
            return False
        self.done(key)
        return True

    def progress(self, done: int, total: int, text: str) -> None:
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.detail.setText(self.detail.fontMetrics().elidedText(text, Qt.ElideMiddle, 460))

    def offer_skip(self, after_ms: int = SKIP_AFTER_MS) -> None:
        QTimer.singleShot(after_ms, self, self.skip.show)

    def finish(self) -> None:
        self._finished = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802 - mientras carga no se cierra (Alt+F4 dejaría la app a medias)
        if self._finished:
            event.accept()
        else:
            event.ignore()
