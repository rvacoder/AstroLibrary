"""
compare_dialog.py
=================

Comparador de un par de tomas en el Analizador: la mejor de su filtro (izquierda) y la elegida (derecha), con
cortina y zoom/paneo comunes. Se intenta alinearlas por sus estrellas (``star_align``); si no se puede, la
cortina se muestra igual, sin alinear y con aviso. Cada imagen tiene sus propios giros y volteo; solo cambia lo
que se ve en esta ventana: los archivos no se tocan. Leer y alinear va en un hilo, con indicador de carga.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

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
    """(imagen de la mejor, imagen de la elegida, alineación o ``None``). Se ejecuta fuera del hilo de la UI.
    ``None`` entero si se canceló entre un paso y otro."""
    stop = cancelled or (lambda: False)
    base = load_display_data(best)
    if stop():
        return None
    moving = load_display_data(other)
    if stop():
        return None
    try:
        match = star_align.align(base, moving)
    except Exception:  # noqa: BLE001 - sin alineación se compara igual
        match = None
    return stretch_to_display(base, stretch), stretch_to_display(moving, stretch), match


class CurtainView(QWidget):
    """Dos imágenes en las mismas coordenadas: ``a`` a la izquierda de la cortina y ``b`` a la derecha."""

    split_changed = Signal(float)
    turned = Signal()                  # cambió la orientación de alguna imagen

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

    def _turn(self, key: str, linear: np.ndarray) -> None:
        """Aplica ``linear`` (2×2) a la imagen ``key`` ("a" o "b") alrededor de su centro; la otra no cambia."""
        if not self.pixmaps:
            return
        cx, cy = self._center(key)
        turn = np.eye(3)
        turn[:2, :2] = linear
        self.matrix[key] = _translation(cx, cy) @ turn @ _translation(-cx, -cy) @ self.matrix[key]
        self._reoriented()

    def _reoriented(self) -> None:
        if self.fitted:
            self.fit()
        self.update()
        self.turned.emit()

    def rotate(self, key: str, degrees: int) -> None:
        """Giro en sentido horario (múltiplos de 90°)."""
        c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[degrees % 360]
        self._turn(key, np.array([[c, -s], [s, c]], dtype=float))

    def mirror(self, key: str) -> None:
        self._turn(key, np.array([[-1.0, 0.0], [0.0, 1.0]]))

    def _aligned_b(self) -> np.ndarray:
        """Dónde va ``b`` para quedar alineada con ``a`` tal como esté girada ahora."""
        return self.matrix["a"] @ np.linalg.inv(self.base["a"]) @ self.base["b"]

    def is_aligned(self) -> bool:
        return bool(self.pixmaps) and np.allclose(self.matrix["b"], self._aligned_b())

    def realign(self) -> None:
        if self.pixmaps:
            self.matrix["b"] = self._aligned_b()
            self._reoriented()

    def reset_orientation(self) -> None:
        self.matrix = {k: m.copy() for k, m in self.base.items()}
        self.fit()
        self.turned.emit()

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


class _Loading(QFrame):
    """Aviso con barra indeterminada, centrado sobre la vista mientras se leen y alinean las tomas."""

    def __init__(self, view: QWidget):
        super().__init__(view)
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        self.text = QLabel(tr("Alineando…", "Aligning…"))
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setStyleSheet("background: transparent;")
        lay.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(240)
        lay.addWidget(self.bar)
        view.installEventFilter(self)
        self._center()

    def _center(self) -> None:
        self.adjustSize()
        self.move((self.parentWidget().width() - self.width()) // 2, (self.parentWidget().height() - self.height()) // 2)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Resize:
            self._center()
        return False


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
        self._closed = False

        lay = QVBoxLayout(self)
        self.view = CurtainView(colors["bg"], colors["accent"], self)

        # cada imagen, encima de su lado: nombre y sus propios giros
        head = QHBoxLayout()
        self.label_best = QLabel("◀ " + tr("La mejor", "Best") + ": " + self._describe(best, scores, value))
        self.label_other = QLabel(self._describe(other, scores, value) + " ▶")
        self.turn_buttons: dict[str, tuple] = {}
        for key, label, side in (("a", self.label_best, Qt.AlignLeft), ("b", self.label_other, Qt.AlignRight)):
            column = QVBoxLayout()
            label.setAlignment(side)
            label.setWordWrap(True)
            column.addWidget(label)
            row = QHBoxLayout()
            if side == Qt.AlignRight:
                row.addStretch(1)
            self.turn_buttons[key] = self._turn_controls(row, key)
            if side == Qt.AlignLeft:
                row.addStretch(1)
            column.addLayout(row)
            head.addLayout(column, 1)
        lay.addLayout(head)

        self.notice = QLabel()
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("muted")
        lay.addWidget(self.notice)

        lay.addWidget(self.view, 1)
        self.loading = _Loading(self.view)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(500)
        self.slider.setToolTip(tr("Cortina", "Curtain"))
        self.slider.valueChanged.connect(lambda v: self.view.set_split(v / 1000))
        self.view.split_changed.connect(lambda v: self.slider.setValue(round(v * 1000)))
        lay.addWidget(self.slider)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_realign = QPushButton(tr("Realinear", "Realign"))
        self.btn_realign.setToolTip(tr("Vuelve a poner la comparada sobre la mejor",
                                       "Puts the compared frame back over the best one"))
        self.btn_reset = QPushButton(tr("Restablecer", "Reset"))
        self.btn_reset.setToolTip(tr("Quita los giros y muestra la imagen completa",
                                     "Removes the rotations and shows the full image"))
        close = QPushButton(tr("Cerrar", "Close"))
        for button in (self.btn_realign, self.btn_reset, close):
            button.setAutoDefault(False)
            row.addWidget(button)
        self.btn_realign.setEnabled(False)
        self.btn_reset.setEnabled(False)
        self.btn_realign.clicked.connect(self.view.realign)
        self.btn_reset.clicked.connect(self.view.reset_orientation)
        close.clicked.connect(self.reject)
        lay.addLayout(row)
        QShortcut(QKeySequence(Qt.Key_F), self, activated=self.view.fit)
        self.view.turned.connect(self._update_alignment)

        # El hilo cuelga de la aplicación: cerrar la ventana no espera a que termine; su resultado se ignora.
        app = QApplication.instance()
        self._worker = TaskWorker(load_pair, best, other, stretch, parent=app)
        self._worker.result.connect(self._loaded)
        self._worker.error.connect(self._failed)
        self._worker.finished.connect(self._worker.deleteLater)
        app.aboutToQuit.connect(self._worker.wait)
        self._worker.start()

    def _turn_controls(self, row: QHBoxLayout, key: str) -> tuple:
        buttons = []
        for text, tip, action in (
                ("↺ 90°", tr("Girar a la izquierda", "Rotate left"), lambda: self.view.rotate(key, 270)),
                ("↻ 90°", tr("Girar a la derecha", "Rotate right"), lambda: self.view.rotate(key, 90)),
                ("180°", tr("Girar 180°", "Rotate 180°"), lambda: self.view.rotate(key, 180)),
                (tr("Voltear", "Mirror"), tr("Voltear en horizontal", "Mirror horizontally"),
                 lambda: self.view.mirror(key))):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            button.setEnabled(False)
            button.clicked.connect(lambda _=False, run=action: run())
            row.addWidget(button)
            buttons.append(button)
        return tuple(buttons)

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
        if self._closed or result is None:
            return
        best, other, self.match = result
        self.loading.hide()
        self.view.set_images(best, other, None if self.match is None else self.match.matrix)
        for button in (*self.turn_buttons["a"], *self.turn_buttons["b"], self.btn_reset):
            button.setEnabled(True)
        if self.match is None:
            self.btn_realign.setVisible(False)
        self._update_alignment()
        self.ready = True

    def _update_alignment(self) -> None:
        """El aviso y «Realinear» según si las dos imágenes siguen una sobre otra."""
        if self.match is None:
            self._warn(tr("Sin alinear: no hay suficientes estrellas coincidentes. Si hubo cambio de meridiano, gira "
                          "una de las dos 180°.",
                          "Not aligned: not enough matching stars. After a meridian flip, rotate one of them 180°."))
            return
        aligned = self.view.is_aligned()
        self.btn_realign.setEnabled(not aligned)
        if aligned:
            self.notice.setStyleSheet("")
            self.notice.setText(tr("Alineadas por estrellas ({n} coinciden)", "Aligned by stars ({n} matched)",
                                   n=self.match.inliers))
        else:
            self._warn(tr("Desalineadas por el giro: «Realinear» las vuelve a superponer.",
                          "No longer aligned after rotating: “Realign” overlays them again."))

    def _warn(self, text: str) -> None:
        self.notice.setStyleSheet("color: #ffb454; font-weight: 600;")
        self.notice.setText("⚠ " + text)

    def _failed(self, text: str) -> None:
        if self._closed:
            return
        self.loading.hide()
        self.notice.setText(tr("No se pudieron leer las tomas: {e}", "Could not read the frames: {e}",
                               e=text.strip().splitlines()[-1]))

    def done(self, result: int) -> None:
        self._closed = True
        self._worker.cancel()
        super().done(result)
