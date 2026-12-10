"""
compare_dialog.py
=================

Comparador de un par de tomas en el Analizador: la mejor de su filtro (izquierda) y la elegida (derecha), con
cortina y zoom/paneo comunes. Se intenta alinearlas por sus estrellas (``star_align``); si no se puede, la
cortina se muestra igual, sin alinear y con aviso. Girar y voltear solo cambia lo que se ve en esta ventana:
los archivos no se tocan.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from . import star_align
from .fits_processor import FrameInfo, load_display_data, stretch_to_display
from .i18n import tr
from .workers import TaskWorker

SPLIT_GRAB = 12         # px a cada lado de la línea para arrastrar la cortina
MAX_ZOOM = 40.0         # veces el encuadre completo


def _translation(x: float, y: float) -> np.ndarray:
    return np.array([[1.0, 0.0, x], [0.0, 1.0, y], [0.0, 0.0, 1.0]])


def _to_qimage(img: np.ndarray) -> QImage:
    img = np.ascontiguousarray(img)
    h, w = img.shape[:2]
    fmt = QImage.Format_RGB888 if img.ndim == 3 else QImage.Format_Grayscale8
    return QImage(img.data, w, h, img.strides[0], fmt).copy()


def load_pair(best: FrameInfo, other: FrameInfo, stretch: bool, progress=None, cancelled=None):
    """(imagen de la mejor, imagen de la elegida, alineación o ``None``). Se ejecuta fuera del hilo de la UI."""
    base, moving = load_display_data(best), load_display_data(other)
    try:
        match = star_align.align(base, moving)
    except Exception:  # noqa: BLE001 - sin alineación se compara igual
        match = None
    return stretch_to_display(base, stretch), stretch_to_display(moving, stretch), match


class CurtainView(QWidget):
    """Dos imágenes en las mismas coordenadas: ``a`` a la izquierda de la cortina y ``b`` a la derecha."""

    split_changed = Signal(float)

    def __init__(self, background: str, accent: str, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 320)
        self.setMouseTracking(True)
        self._background, self._accent = QColor(background), QColor(accent)
        self.pixmaps: dict[str, QPixmap] = {}
        self.base: dict[str, np.ndarray] = {}        # imagen → mundo, sin giros
        self.matrix: dict[str, np.ndarray] = {}      # imagen → mundo, con los giros de esta ventana
        self.split = 0.5
        self.zoom = 1.0
        self.offset = np.zeros(2)
        self.fitted = True
        self._drag: Optional[str] = None
        self._last = QPointF()

    def set_images(self, a: np.ndarray, b: np.ndarray, align: Optional[np.ndarray]) -> None:
        self.pixmaps = {"a": QPixmap.fromImage(_to_qimage(a)), "b": QPixmap.fromImage(_to_qimage(b))}
        if align is None:      # sin alinear: mismo ancho y centradas
            k = a.shape[1] / b.shape[1]
            align = _translation(a.shape[1] / 2, a.shape[0] / 2) @ np.diag([k, k, 1.0]) \
                @ _translation(-b.shape[1] / 2, -b.shape[0] / 2)
        self.base = {"a": np.eye(3), "b": align}
        self.reset_orientation()

    # ---------------------------------------------------------- orientación #
    def _center(self, key: str) -> np.ndarray:
        pix = self.pixmaps[key]
        return (self.matrix[key] @ np.array([pix.width() / 2, pix.height() / 2, 1.0]))[:2]

    def _turn(self, which: str, linear: np.ndarray) -> None:
        """Aplica ``linear`` (2×2) a la imagen ``which`` ("a", "b" o "both") sin moverla de sitio."""
        if not self.pixmaps:
            return
        keys = ("a", "b") if which == "both" else (which,)
        cx, cy = self._center("a" if which == "both" else which)
        turn = np.eye(3)
        turn[:2, :2] = linear
        turn = _translation(cx, cy) @ turn @ _translation(-cx, -cy)
        for key in keys:
            self.matrix[key] = turn @ self.matrix[key]
        if self.fitted:
            self.fit()
        self.update()

    def rotate(self, which: str, degrees: int) -> None:
        """Giro en sentido horario (múltiplos de 90°)."""
        c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[degrees % 360]
        self._turn(which, np.array([[c, -s], [s, c]], dtype=float))

    def mirror(self, which: str) -> None:
        self._turn(which, np.array([[-1.0, 0.0], [0.0, 1.0]]))

    def reset_orientation(self) -> None:
        self.matrix = {k: m.copy() for k, m in self.base.items()}
        self.fit()

    # ------------------------------------------------------------ encuadre #
    def _fit_zoom(self) -> tuple[float, np.ndarray]:
        pix = self.pixmaps["a"]
        corners = np.array([[0, 0, 1], [pix.width(), 0, 1], [0, pix.height(), 1], [pix.width(), pix.height(), 1]])
        points = (self.matrix["a"] @ corners.T).T[:, :2]
        low, high = points.min(axis=0), points.max(axis=0)
        zoom = 0.98 * min(self.width() / (high[0] - low[0]), self.height() / (high[1] - low[1]))
        return float(zoom), np.array([self.width(), self.height()]) / 2 - zoom * (low + high) / 2

    def fit(self) -> None:
        if self.pixmaps:
            self.zoom, self.offset = self._fit_zoom()
            self.fitted = True
            self.update()

    def zoom_at(self, x: float, y: float, factor: float) -> None:
        """Zoom alrededor del punto (x, y) de la ventana."""
        if not self.pixmaps:
            return
        fit = self._fit_zoom()[0]
        zoom = min(max(self.zoom * factor, fit * 0.5), fit * MAX_ZOOM)
        point = np.array([x, y])
        self.offset = point - (point - self.offset) * (zoom / self.zoom)
        self.zoom = zoom
        self.fitted = False
        self.update()

    def set_split(self, value: float) -> None:
        value = min(max(float(value), 0.0), 1.0)
        if value != self.split:
            self.split = value
            self.split_changed.emit(value)
            self.update()

    # -------------------------------------------------------------- eventos #
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._background)
        if not self.pixmaps:
            return
        x = round(self.split * self.width())
        view = np.array([[self.zoom, 0, self.offset[0]], [0, self.zoom, self.offset[1]], [0, 0, 1.0]])
        for key, clip in (("a", QRectF(0, 0, x, self.height())), ("b", QRectF(x, 0, self.width() - x, self.height()))):
            m = view @ self.matrix[key]
            painter.save()
            painter.setClipRect(clip)
            # al ampliar se ven los píxeles tal cual
            painter.setRenderHint(QPainter.SmoothPixmapTransform, bool(self.zoom < 2.0))
            painter.setTransform(QTransform(m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2]))
            painter.drawPixmap(0, 0, self.pixmaps[key])
            painter.restore()
        painter.setPen(QPen(self._accent, 2))
        painter.drawLine(x, 0, x, self.height())
        painter.setBrush(self._accent)
        painter.drawEllipse(QPointF(x, self.height() / 2), 8, 8)

    def _on_curtain(self, x: float) -> bool:
        return abs(x - self.split * self.width()) <= SPLIT_GRAB

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._last = event.position()
            self._drag = "split" if self._on_curtain(self._last.x()) else "pan"

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._drag == "split":
            self.set_split(pos.x() / max(self.width(), 1))
        elif self._drag == "pan":
            self.offset = self.offset + np.array([pos.x() - self._last.x(), pos.y() - self._last.y()])
            self.fitted = False
            self.update()
        else:
            self.setCursor(Qt.SplitHCursor if self._on_curtain(pos.x()) else Qt.OpenHandCursor)
        self._last = pos

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, _event) -> None:  # noqa: N802
        self.fit()

    def wheelEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        self.zoom_at(pos.x(), pos.y(), 1.0015 ** event.angleDelta().y())

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self.fitted:
            self.fit()
        super().resizeEvent(event)


class CompareDialog(QDialog):
    def __init__(self, parent: QWidget, best: FrameInfo, other: FrameInfo, scores: dict, stretch: bool,
                 colors: dict, value=getattr):
        super().__init__(parent)
        self.setWindowTitle(tr("Comparar con la mejor · {f}", "Compare with best · {f}", f=best.filter_name))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        if parent is not None:
            self.resize(int(parent.width() * 0.9), int(parent.height() * 0.9))
        self.match = None
        self.ready = False

        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        self.label_best = QLabel("◀ " + tr("La mejor", "Best") + ": " + self._describe(best, scores, value))
        self.label_other = QLabel(self._describe(other, scores, value) + " ▶")
        self.label_other.setAlignment(Qt.AlignRight)
        for label in (self.label_best, self.label_other):
            label.setWordWrap(True)
            head.addWidget(label, 1)
        lay.addLayout(head)

        self.notice = QLabel(tr("Cargando y alineando por estrellas…", "Loading and aligning by stars…"))
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("muted")
        lay.addWidget(self.notice)

        self.view = CurtainView(colors["bg"], colors["accent"], self)
        lay.addWidget(self.view, 1)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(500)
        self.slider.setToolTip(tr("Cortina", "Curtain"))
        self.slider.valueChanged.connect(lambda v: self.view.set_split(v / 1000))
        self.view.split_changed.connect(lambda v: self.slider.setValue(round(v * 1000)))
        lay.addWidget(self.slider)

        row = QHBoxLayout()
        label = QLabel(tr("Girar", "Rotate"))
        label.setObjectName("muted")
        row.addWidget(label)
        self.target = QComboBox()
        self.target.addItem(tr("la comparada", "the compared frame"), "b")
        self.target.addItem(tr("la mejor", "the best frame"), "a")
        self.target.addItem(tr("las dos", "both"), "both")
        row.addWidget(self.target)
        self.btn_left = QPushButton("↺ 90°")
        self.btn_right = QPushButton("↻ 90°")
        self.btn_half = QPushButton("180°")
        self.btn_mirror = QPushButton(tr("Voltear", "Mirror"))
        self.btn_reset = QPushButton(tr("Restablecer", "Reset"))
        self.btn_reset.setToolTip(tr("Quita los giros y muestra la imagen completa",
                                     "Removes the rotations and shows the full image"))
        self.buttons = (self.btn_left, self.btn_right, self.btn_half, self.btn_mirror, self.btn_reset)
        for button in self.buttons:
            button.setEnabled(False)
            button.setAutoDefault(False)
            row.addWidget(button)
        self.btn_left.clicked.connect(lambda: self.view.rotate(self.target.currentData(), 270))
        self.btn_right.clicked.connect(lambda: self.view.rotate(self.target.currentData(), 90))
        self.btn_half.clicked.connect(lambda: self.view.rotate(self.target.currentData(), 180))
        self.btn_mirror.clicked.connect(lambda: self.view.mirror(self.target.currentData()))
        self.btn_reset.clicked.connect(self.view.reset_orientation)
        row.addStretch(1)
        hint = QLabel(tr("Rueda: zoom · arrastrar: mover · el giro es solo para ver",
                         "Wheel: zoom · drag: pan · rotation is for viewing only"))
        hint.setObjectName("muted")
        row.addWidget(hint)
        close = QPushButton(tr("Cerrar", "Close"))
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        QShortcut(QKeySequence(Qt.Key_F), self, activated=self.view.fit)

        self._worker = TaskWorker(load_pair, best, other, stretch, parent=self)
        self._worker.result.connect(self._loaded)
        self._worker.error.connect(self._failed)
        self._worker.start()

    @staticmethod
    def _describe(f: FrameInfo, scores: dict, value) -> str:
        text = f.name
        if f.uid in scores:
            text += " · " + tr("puntuación {s}", "score {s}", s=f"{scores[f.uid]:.0f}")
        fwhm, ecc = value(f, "fwhm"), value(f, "eccentricity")
        if fwhm is not None:
            text += f" · FWHM {fwhm:.2f}"
        if ecc is not None:
            text += f" · Ecc {ecc:.2f}"
        return text

    def _loaded(self, result) -> None:
        best, other, self.match = result
        self.view.set_images(best, other, None if self.match is None else self.match.matrix)
        for button in self.buttons:
            button.setEnabled(True)
        if self.match is None:
            self.notice.setObjectName("")
            self.notice.setStyleSheet("color: #ffb454; font-weight: 600;")
            self.notice.setText("⚠ " + tr(
                "Sin alinear: no hay suficientes estrellas coincidentes. Si hubo cambio de meridiano, gira la toma "
                "comparada 180°.",
                "Not aligned: not enough matching stars. After a meridian flip, rotate the compared frame 180°."))
        else:
            # alineadas, lo natural es girar las dos juntas para no deshacer la alineación
            self.target.setCurrentIndex(self.target.findData("both"))
            self.notice.setText(tr("Alineadas por estrellas ({n} coinciden)", "Aligned by stars ({n} matched)",
                                   n=self.match.inliers))
        self.ready = True

    def _failed(self, text: str) -> None:
        self.notice.setText(tr("No se pudieron leer las tomas: {e}", "Could not read the frames: {e}",
                               e=text.strip().splitlines()[-1]))

    def done(self, result: int) -> None:
        self._worker.wait()
        super().done(result)
