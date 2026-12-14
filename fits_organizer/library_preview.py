"""
library_preview.py
==================

Panel de **vista previa** de la pantalla principal: la imagen del archivo elegido en el listado (FITS con auto
stretch, o JPG/PNG) y sus datos de encabezado. Solo lee. La imagen se prepara en un hilo aparte; si mientras
tanto se elige otro archivo, la carga anterior se abandona (``workers.LatestLoader``).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout

from . import importer as im
from .fits_processor import prepare_display_image, read_frame_info
from .i18n import tr
from .importer import human_size
from .workers import LatestLoader, Superseded

PICTURE_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff")


def _to_qimage(img: np.ndarray) -> QImage:
    data = np.ascontiguousarray(img)
    h, w = data.shape[:2]
    fmt = QImage.Format_RGB888 if data.ndim == 3 else QImage.Format_Grayscale8
    return QImage(data.data, w, h, int(data.strides[0]), fmt).copy()


def _describe(path: Path, info=None) -> str:
    lines = [path.name]
    if info is not None and not info.error:
        parts = []
        kind = im.kind_from_imagetyp(getattr(info.detection, "imagetyp", ""))
        if kind in (im.KIND_DARK, im.KIND_DARKFLAT, im.KIND_FLAT, im.KIND_BIAS):
            parts.append(tr("{k} (solo lectura)", "{k} (read only)", k=kind))
        parts.append(str(info.filter_name))
        if info.exptime is not None:
            parts.append(f"{info.exptime:g} s")
        parts.append(f"{info.width} × {info.height}")
        lines.append(" · ".join(parts))
        if info.date_obs:
            lines.append(info.date_obs.replace("T", " ")[:19] + " UTC")
    try:
        stat = path.stat()
        lines.append(human_size(stat.st_size) + " · " + datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"))
    except OSError:
        pass
    return "\n".join(lines)


def _load(path: Path, check) -> tuple:
    """``(QImage | None, texto, aviso)`` del archivo; ``check`` corta la carga si ya se eligió otro. ``aviso`` ocupa
    el sitio de la imagen cuando el archivo está dañado (vacío en los demás)."""
    image: Optional[QImage] = None
    warning = ""
    damaged = tr("⚠ Archivo FITS dañado: no se puede mostrar la imagen",
                 "⚠ Damaged FITS file: the image cannot be shown")
    try:
        if im.is_fits_name(path.name):
            info = read_frame_info(path)
            text = _describe(path, info)
            if info.error:
                text += "\n" + info.error
                if not info.no_image:
                    warning = damaged
            else:
                image = _to_qimage(prepare_display_image(info, True, check))
        else:
            text = _describe(path)
            if path.suffix.lower() in PICTURE_SUFFIXES:
                check()
                picture = QImage(str(path))
                image = None if picture.isNull() else picture
    except Superseded:
        raise
    except Exception as exc:  # noqa: BLE001 - un archivo dañado solo se queda sin vista previa
        text = f"{path.name}\n{type(exc).__name__}: {exc}"
        if im.is_fits_name(path.name):
            warning = damaged
    return image, text, warning


class _Picture(QLabel):
    """Imagen ajustada al hueco, conservando la proporción."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source: Optional[QPixmap] = None
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setMinimumSize(60, 60)
        self.setWordWrap(True)

    def show_pixmap(self, pixmap: Optional[QPixmap], message: str = "") -> None:
        self.source = pixmap
        if pixmap is None:
            self.setPixmap(QPixmap())
            self.setText(message)
        else:
            self._fit()

    def _fit(self) -> None:
        if self.source is not None and self.width() > 0 and self.height() > 0:
            self.setPixmap(self.source.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class PreviewPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.path: Optional[Path] = None
        self._loader = LatestLoader(self)
        self._loader.loaded.connect(self._on_loaded)
        self.picture = _Picture()
        self.info = QLabel()
        self.info.setObjectName("muted")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.picture, 1)
        lay.addWidget(self.info)
        self.setMinimumWidth(200)
        self.show_file(None)

    def show_file(self, path: Optional[Path]) -> None:
        self._loader.cancel()
        self.path = Path(path) if path else None
        self.info.setText("")
        if self.path is None:
            self.picture.show_pixmap(None, tr("Selecciona un archivo para ver su imagen",
                                              "Select a file to see its image"))
            return
        self.picture.show_pixmap(None, tr("Cargando…", "Loading…"))
        target = self.path
        self._loader.request(target, lambda check: _load(target, check))

    def _on_loaded(self, path, result) -> None:
        if path != self.path:
            return
        image, text, warning = (None, f"{path.name}\n{result}", "") if isinstance(result, Exception) else result
        self.info.setText(text)
        self.picture.show_pixmap(None if image is None else QPixmap.fromImage(image),
                                 warning or tr("Sin vista previa", "No preview"))

    def release(self) -> None:
        """Termina las lecturas en curso y olvida el archivo (antes de mover archivos o cerrar)."""
        self._loader.wait(10000)
        self.show_file(None)
