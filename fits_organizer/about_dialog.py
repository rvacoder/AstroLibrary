"""
about_dialog.py
===============

«Acerca de»: el logo de la app y el del desarrollador, la versión, el mensaje de AstroVandrac, el enlace para
comentar en GitHub y la licencia de uso (el archivo ``LICENSE`` que acompaña a la app).
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import RESOURCE_DIR, __version__
from .i18n import tr

APP_LOGO = RESOURCE_DIR / "assets" / "fits_organizer.png"
AUTHOR_LOGO = RESOURCE_DIR / "assets" / "astrovandrac_logo.png"
LICENSE_PATH = RESOURCE_DIR / "LICENSE"
THIRD_PARTY_DIR = RESOURCE_DIR / "third_party_licenses"      # LGPL y demás avisos de las bibliotecas
ISSUES_URL = "https://github.com/rvacoder/AstroLibrary/issues"
LICENSE_URL = "https://polyformproject.org/licenses/noncommercial/1.0.0"


def _tinted(pix: QPixmap, color: QColor) -> QPixmap:
    """La silueta de ``pix`` (su transparencia) pintada de ``color``."""
    out = QPixmap(pix)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(out.rect(), color)
    painter.end()
    return out


def logo_label(path, width: int, adapt: bool = False) -> QLabel:
    """Etiqueta con la imagen a ``width`` px (nítida en pantallas de alta densidad). Vacía si falta el archivo."""
    label = QLabel()
    label.setAlignment(Qt.AlignCenter)
    pix = QPixmap(str(path))
    if not pix.isNull():
        ratio = label.devicePixelRatioF()
        pix = pix.scaledToWidth(round(width * ratio), Qt.SmoothTransformation)
        palette = QApplication.palette()
        if adapt and palette.color(QPalette.Window).lightness() > 127:    # logo blanco sobre un tema claro
            pix = _tinted(pix, palette.color(QPalette.WindowText))
        pix.setDevicePixelRatio(ratio)
        label.setPixmap(pix)
    label.setStyleSheet("background: transparent;")
    return label


def about_paragraphs() -> list[str]:
    return [
        tr("Hola, soy AstroVandrac, astrofotógrafo.",
           "Hi, I’m AstroVandrac, an astrophotographer."),
        tr("Astro Library nació de una necesidad propia: con los años se volvió complicado seguir manteniendo un orden "
           "en mis tomas. Después de cada noche de captura tenía cientos de archivos FITS repartidos entre sesiones, "
           "cámaras y filtros, y revisarlos a mano me quitaba tiempo que prefería dedicar al cielo y al procesado. Así "
           "que escribí una herramienta que los ordena, los analiza y me ayuda a decidir qué tomas valen la pena.",
           "Astro Library was born from a need of my own: over the years it became hard to keep my frames in order. "
           "After every night of capture I had hundreds of FITS files spread across sessions, cameras and filters, and "
           "going through them by hand took away time I would rather spend on the sky and on processing. So I wrote a "
           "tool that sorts them, analyzes them and helps me decide which frames are worth keeping."),
        tr("Esta app es gratuita, hecha por un astrofotógrafo para otros astrofotógrafos. No busco ganar dinero con "
           "ella: la comparto con la esperanza de que te ahorre horas de trabajo, mantenga tus sesiones en orden y te "
           "deje más tiempo para lo que importa, apuntar el telescopio y disfrutar del resultado.",
           "This app is free, made by an astrophotographer for other astrophotographers. I’m not looking to make money "
           "with it: I share it hoping it saves you hours of work, keeps your sessions in order and leaves you more "
           "time for what matters, pointing the telescope and enjoying the result."),
        tr("Astro Library importa tus tomas directamente desde un ASIAIR, un Stellavita y cualquier memoria USB o unidad "
           "externa con archivos FITS: al conectarla, la detecta y te ofrece importar.",
           "Astro Library imports your frames straight from an ASIAIR, a Stellavita and any USB stick or external drive "
           "with FITS files: plug it in and it detects it and offers to import."),
        tr("Está en constante evolución y se alimenta de lo que viven otros astrofotógrafos con equipos y flujos de "
           "trabajo distintos al mío. Si encuentras un fallo, tienes una idea o algo no funciona con tu cámara, abre "
           "un comentario en el repositorio de GitHub; es la vía para contactarme, ya que no puedo dedicarle mucho "
           "tiempo a la app.",
           "It keeps evolving and feeds on the experience of other astrophotographers with equipment and workflows "
           "different from mine. If you find a bug, have an idea or something does not work with your camera, open an "
           "issue in the GitHub repository; that is the way to reach me, since I cannot devote much time to the app."),
        tr("Cielos despejados,\nAstroVandrac.", "Clear skies,\nAstroVandrac."),
    ]


def license_text() -> str:
    try:
        return LICENSE_PATH.read_text(encoding="utf-8")
    except OSError:
        return tr("No se encontró el archivo LICENSE. Licencia PolyForm Noncommercial 1.0.0: {u}",
                  "The LICENSE file was not found. PolyForm Noncommercial License 1.0.0: {u}", u=LICENSE_URL)


class LicenseDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Licencia de uso", "License"))
        self.resize(720, 600)
        lay = QVBoxLayout(self)
        note = QLabel(tr("Puedes usar, compartir y modificar la app sin fines comerciales: nadie puede ganar dinero "
                         "con ella. El texto legal (en inglés) es este.",
                         "You may use, share and modify the app for noncommercial purposes: nobody may make money "
                         "with it. This is the legal text."))
        note.setWordWrap(True)
        lay.addWidget(note)
        self.text = QPlainTextEdit(license_text())
        self.text.setReadOnly(True)
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.btn_third_party = QPushButton(tr("Bibliotecas de terceros…", "Third-party libraries…"))
        self.btn_third_party.setToolTip(tr("Abre la carpeta con sus licencias", "Opens the folder with their licenses"))
        self.btn_third_party.setAutoDefault(False)
        self.btn_third_party.setEnabled(THIRD_PARTY_DIR.is_dir())
        self.btn_third_party.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(THIRD_PARTY_DIR))))
        row.addWidget(self.btn_third_party)
        row.addStretch(1)
        close = QPushButton(tr("Cerrar", "Close"))
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)


class AboutDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Acerca de Astro Library", "About Astro Library"))
        self.resize(620, 540)
        lay = QVBoxLayout(self)

        head = QHBoxLayout()
        head.addWidget(logo_label(APP_LOGO, 72))
        titles = QVBoxLayout()
        title = QLabel("Astro Library")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        version = QLabel(tr("Versión {v}", "Version {v}", v=__version__))
        version.setObjectName("muted")
        titles.addStretch(1)
        titles.addWidget(title)
        titles.addWidget(version)
        titles.addStretch(1)
        head.addLayout(titles)
        head.addStretch(1)
        head.addWidget(logo_label(AUTHOR_LOGO, 180, adapt=True))
        lay.addLayout(head)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        self.paragraphs = []
        for text in about_paragraphs():
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            body_lay.addWidget(label)
            self.paragraphs.append(label)
        body_lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        row = QHBoxLayout()
        self.btn_github = QPushButton(tr("Comentar en GitHub", "Comment on GitHub"))
        self.btn_github.setToolTip(ISSUES_URL)
        self.btn_license = QPushButton(tr("Licencia de uso", "License"))
        self.btn_close = QPushButton(tr("Cerrar", "Close"))
        self.btn_close.setDefault(True)
        row.addWidget(self.btn_github)
        row.addWidget(self.btn_license)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_github.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ISSUES_URL)))
        self.btn_license.clicked.connect(lambda: LicenseDialog(self).exec())
        self.btn_close.clicked.connect(self.reject)
