"""
drive_watch.py
==============

Avisa cuando se **conecta** una memoria USB (o tarjeta, o disco externo) con tomas mientras la app está abierta,
para abrir Importar con esa unidad. No importa nada.

Cada pocos segundos, en un hilo, se listan los volúmenes montados (barato). Solo de los **nuevos** se mira si son
externos (``drive_types``) y si traen tomas (``importer.recognize_source``). Los que ya estaban al arrancar y la
unidad de la librería se ignoran. Con la app ocupada o un diálogo abierto, la unidad espera y se reintenta.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from . import drive_types
from . import importer as im
from . import main as M
from .workers import TaskWorker

SETTING = "import_on_usb"           # preferencia; activada si no está guardada
POLL_MS = 3000
PROBE_SECONDS = 5.0                 # lo que se busca una toma en una unidad sin formato conocido


def enabled(settings: dict) -> bool:
    return bool(settings.get(SETTING, True))


def has_frames(drive: Path, cancelled: Callable = lambda: False) -> bool:
    """¿Trae algo que Importar vaya a listar en Automático? Si no aparece a tiempo, no se molesta."""
    sources = im.recognize_source(drive, cancelled=cancelled, probe_seconds=PROBE_SECONDS, if_timeout=False)
    # un ASIAIR / Stellavita recién formateado se reconoce por sus carpetas: sin tomas dentro, no se avisa
    return any(src.kind == im.SRC_GENERIC or
               any(im.has_fits(d, PROBE_SECONDS, cancelled) for d in src.scan_dirs) for src in sources)


def _holds(drive: Path, folder: Optional[Path]) -> bool:
    return folder is not None and (folder == drive or drive in folder.parents)


class DriveWatcher(QObject):
    def __init__(self, window: Callable, parent: Optional[QObject] = None, *, interval: int = POLL_MS,
                 volumes: Callable = drive_types.mounted_volumes, external: Callable = drive_types.is_external,
                 frames: Callable = has_frames):
        super().__init__(parent)
        self._window = window                    # la ventana principal viva (cambia al cambiar de idioma)
        self._volumes, self._external, self._frames = volumes, external, frames
        self.known: Optional[set] = None         # None hasta la primera lectura: lo ya conectado no cuenta
        self.pending: list = []                  # unidades nuevas con tomas, a la espera de abrir Importar
        self.worker: Optional[TaskWorker] = None
        self.timer = QTimer(self)
        self.timer.setInterval(interval)
        self.timer.timeout.connect(self.poll)

    def start(self) -> None:
        self.timer.start()
        self.poll()

    def stop(self) -> None:
        self.timer.stop()
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait()

    # ------------------------------------------------------------- sondeo #
    def poll(self) -> None:
        if self.worker is not None:              # la lectura anterior aún no acaba (unidad lenta)
            return
        known = None if self.known is None else set(self.known)
        wanted = enabled(M.load_settings())
        base = getattr(self._window(), "base", None)

        def work(progress, cancelled):
            now = [Path(p) for p in self._volumes()]
            found = []
            if known is not None and wanted:     # apagado: se anota lo conectado y nada más
                for drive in now:
                    if cancelled():
                        break
                    if drive not in known and not _holds(drive, base) and self._external(drive) \
                            and self._frames(drive, cancelled):
                        found.append(drive)
            return set(now), found

        self.worker = TaskWorker(work, parent=self)
        self.worker.result.connect(self._polled)
        self.worker.finished.connect(self._worker_done)
        self.worker.start()

    def _worker_done(self) -> None:
        self.worker.deleteLater()
        self.worker = None

    def _polled(self, result: tuple) -> None:
        self.known, found = result
        self.pending = [d for d in self.pending if d in self.known and d not in found] + found     # sin las retiradas
        self.open_pending()

    # -------------------------------------------------------------- abrir #
    def _free(self, window) -> bool:
        return window is not None and window.isVisible() and window.base is not None and not window._busy() \
            and QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None

    def open_pending(self) -> None:
        if not self.pending:
            return
        if not enabled(M.load_settings()):
            self.pending.clear()
            return
        window = self._window()
        if window is not None:                   # las que ya se leyeron en un Importar abierto a mano no se repiten
            self.pending = [d for d in self.pending if d not in window.drives_used]
            window.drives_used.clear()
        if not self.pending or not self._free(window):
            return                               # se reintenta en la siguiente vuelta
        drive = self.pending.pop(0)
        if window.isMinimized():
            window.showMaximized()
        window.raise_()
        window.activateWindow()
        QApplication.alert(window)
        window.open_import(drive=drive)
