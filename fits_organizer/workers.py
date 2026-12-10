"""
workers.py
==========

Hilos de fondo para que la interfaz nunca se bloquee:

* ``TaskWorker``      QThread genérico para carga de headers, movimientos y papelera.
* ``AnalysisWorker``  QThread que reparte el análisis con ``sep`` en varios procesos.
* ``DisplayCache`` + ``PrefetchTask``  precarga de imágenes para un Blink fluido.

Todos emiten ``progress(done, total, mensaje)`` para alimentar un ``QProgressDialog``.
"""

from __future__ import annotations

import os
import threading
import traceback
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import QObject, QRunnable, QThread, Signal

from . import error_log
from .analysis_cache import analyze_with_fingerprint
from .batch_analyzer import FrameMetrics
from .fits_processor import FrameInfo, prepare_display_image
from .i18n import ERR_ANALYSIS, tr


# --------------------------------------------------------------------------- #
# Worker genérico
# --------------------------------------------------------------------------- #

class TaskWorker(QThread):
    """Ejecuta ``fn(*args, progress=..., cancelled=...)`` en un hilo aparte."""

    progress = Signal(int, int, str)
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn: Callable, *args, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._fn = fn
        self._args = args
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: D401 - API de Qt
        try:
            out = self._fn(*self._args, progress=self.progress.emit, cancelled=self._cancel.is_set)
            self.result.emit(out)
        except Exception:  # noqa: BLE001
            error_log.write(traceback.format_exc())
            self.error.emit(traceback.format_exc())


# --------------------------------------------------------------------------- #
# Análisis en batch (multiproceso)
# --------------------------------------------------------------------------- #

def default_workers() -> int:
    return max(1, min(8, (os.cpu_count() or 2) - 1))


class AnalysisWorker(QThread):
    """Analiza todas las tomas en paralelo.

    Emite ``frame_done(uid, FrameMetrics)`` por cada toma (se aplica en el hilo
    de la UI) y ``progress`` para el diálogo. Usa procesos para aprovechar
    todos los núcleos; si no es posible (p.ej. entorno restringido) cae a hilos.
    """

    progress = Signal(int, int, str)
    frame_done = Signal(int, object)
    finished_ok = Signal(bool)          # True si terminó, False si se canceló
    error = Signal(str)

    def __init__(self, frames: list[FrameInfo], max_workers: Optional[int] = None,
                 parent: Optional[QObject] = None, e_per_adu: Optional[dict] = None):
        super().__init__(parent)
        # Copia inmutable de lo necesario: no tocamos FrameInfo desde este hilo.
        # e_per_adu: {filtro: e-/ADU} del perfil de equipo (para la SNR); opcional.
        gains = e_per_adu or {}
        self._jobs = [(f.uid, str(f.path), f.bayer_pattern, f.exptime, f.name, gains.get(f.filter_name))
                      for f in frames]
        self._max_workers = max_workers or default_workers()
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _make_executor(self):
        try:
            return ProcessPoolExecutor(max_workers=self._max_workers)
        except Exception:  # noqa: BLE001
            return ThreadPoolExecutor(max_workers=self._max_workers)

    def run(self) -> None:
        total = len(self._jobs)
        done_count = 0
        self.progress.emit(0, total, tr("Iniciando análisis…", "Starting analysis…"))
        try:
            executor = self._make_executor()
            try:
                pending = {}
                job_iter = iter(self._jobs)
                # Ventana limitada de tareas en vuelo para poder cancelar rápido
                window = self._max_workers * 2

                def submit_next() -> bool:
                    try:
                        uid, path, bayer, exp, name, gain = next(job_iter)
                    except StopIteration:
                        return False
                    fut = executor.submit(analyze_with_fingerprint, path, bayer, exp, gain)
                    pending[fut] = (uid, name)
                    return True

                for _ in range(window):
                    if not submit_next():
                        break

                while pending:
                    if self._cancel.is_set():
                        for fut in pending:
                            fut.cancel()
                        self.finished_ok.emit(False)
                        return
                    finished, _ = wait(list(pending), timeout=0.2, return_when=FIRST_COMPLETED)
                    for fut in finished:
                        uid, name = pending.pop(fut)
                        try:
                            metrics = fut.result()
                        except Exception as exc:  # noqa: BLE001 (proceso caído, etc.)
                            metrics = FrameMetrics(error=f"{ERR_ANALYSIS}: {exc}")
                        done_count += 1
                        self.frame_done.emit(uid, metrics)
                        self.progress.emit(done_count, total, tr("Analizado {name}", "Analyzed {name}", name=name))
                        submit_next()
            finally:
                executor.shutdown(wait=not self._cancel.is_set(), cancel_futures=True)
            self.finished_ok.emit(True)
        except Exception:  # noqa: BLE001
            self.error.emit(traceback.format_exc())


# --------------------------------------------------------------------------- #
# Caché de imágenes para el Blink
# --------------------------------------------------------------------------- #

class DisplayCache:
    """LRU thread-safe de imágenes ya estiradas (uint8), limitada por memoria."""

    def __init__(self, max_bytes: int = 1_200_000_000):
        self._data: "OrderedDict[tuple[int, bool], np.ndarray]" = OrderedDict()
        self._bytes = 0
        self._max = max_bytes
        self._lock = threading.Lock()
        self._loading: set[tuple[int, bool]] = set()

    def get(self, key):
        with self._lock:
            img = self._data.get(key)
            if img is not None:
                self._data.move_to_end(key)
            return img

    def put(self, key, img: np.ndarray) -> None:
        with self._lock:
            if key in self._data:
                self._bytes -= self._data.pop(key).nbytes
            self._data[key] = img
            self._bytes += img.nbytes
            while self._bytes > self._max and len(self._data) > 1:
                _, old = self._data.popitem(last=False)
                self._bytes -= old.nbytes

    def mark_loading(self, key) -> bool:
        """True si el que llama debe cargarla (nadie más lo está haciendo)."""
        with self._lock:
            if key in self._data or key in self._loading:
                return False
            self._loading.add(key)
            return True

    def unmark_loading(self, key) -> None:
        with self._lock:
            self._loading.discard(key)

    def invalidate(self, uid: Optional[int] = None) -> None:
        with self._lock:
            if uid is None:
                self._data.clear()
                self._bytes = 0
                return
            for key in [k for k in self._data if k[0] == uid]:
                self._bytes -= self._data.pop(key).nbytes


class PrefetchSignals(QObject):
    loaded = Signal(int, bool)     # uid, stretch


class PrefetchTask(QRunnable):
    """Carga y estira una toma en segundo plano y la deja en la caché."""

    def __init__(self, frame: FrameInfo, stretch: bool, cache: DisplayCache,
                 signals: Optional[PrefetchSignals] = None):
        super().__init__()
        self.setAutoDelete(True)
        # Copias para no compartir estado mutable entre hilos
        self._path = frame.path
        self._bayer = frame.bayer_pattern
        self._uid = frame.uid
        self._stretch = stretch
        self._cache = cache
        self._signals = signals

    def run(self) -> None:
        key = (self._uid, self._stretch)
        try:
            tmp = FrameInfo(path=self._path, bayer_pattern=self._bayer, uid=self._uid)
            img = prepare_display_image(tmp, self._stretch)
            self._cache.put(key, img)
            if self._signals is not None:
                self._signals.loaded.emit(self._uid, self._stretch)
        except Exception:  # noqa: BLE001 - el visor mostrará el error al pedirla
            pass
        finally:
            self._cache.unmark_loading(key)
