"""Arrastrar desde el Explorador / Finder sobre una sesión del árbol: siempre hay una pantalla de confirmación
(copiar o mover, lo detectado y los avisos). Al terminar se pregunta si se quiere ver lo importado. Offscreen, FITS
sintéticos.

Uso: python tests/test_drop_import.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                      # noqa: E402
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl                      # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent                # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                              # noqa: E402
from astro_library import catalog_backup as bk, i18n, import_dialog as D            # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library_window as L, main as M                            # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="soltar_test_"))
M.SETTINGS_PATH = tmp / "settings.json"
bk.MIRROR_ROOT = tmp / "app_backups"
QMessageBox.exec = lambda self: 0
QMessageBox.warning = staticmethod(lambda *a: print("aviso", a[2]))
QMessageBox.critical = staticmethod(lambda *a: print("error", a[2]))
i18n.set_language("es")
# «¿Quieres ver lo importado?»: se anota la pregunta y se contesta según ``see``
asked: list = []
see = {"yes": False}


def question(_parent, _title, text, _buttons, default):
    asked.append((text, default))
    return QMessageBox.Yes if see["yes"] else QMessageBox.No


QMessageBox.question = staticmethod(question)


def chosen():
    return {i.data(L.COL_NAME, L.PATH_ROLE) for i in win.tree.selectedItems()}


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


base = tmp / "libreria"
CAM = {"INSTRUME": "ATR2600C", "BAYERPAT": "RGGB"}
session = base / "ATR2600C" / "2026" / "Session_2026-12-01_T854"
m31 = session / "M31"
make_fits(m31 / "light" / "Ha" / "Light_M31_1.fits", filt="Ha", date_obs="2026-12-01T22:00:00", FOCALLEN=854, **CAM)

# Lo que el usuario hace ante la pantalla de confirmación: se anota y, según «answer», confirma o cancela
shown: list = []
answer = {"confirm": True, "move": False}


def watched_exec(self):
    done = []
    self.finished.connect(lambda _c: done.append(1))
    self.show()
    wait(lambda: done or (not self._preparing and self._worker is None))
    page = self.pages.currentIndex()
    if not done and page == D.PAGE_SUMMARY:
        if answer["move"]:
            self.rb_go_move.setChecked(True)
            wait(lambda: self._worker is None)
        shown.append({"page": page, "text": self.summary_label.text() + self.notes_label.text() + self.detail_label.text(), "go": self.btn_go.isEnabled(),
                      "button": self.btn_go.text(), "radios": self.drop_action.isVisible(),
                      "move": self.rb_go_move.isChecked(), "warnings": [w.code for w in self._plan.warnings]})
        if answer["confirm"] and self.btn_go.isEnabled():
            self.btn_go.click()
            wait(lambda: done or self.pages.currentIndex() == D.PAGE_REPORT)
    elif not done:
        shown.append({"page": page})
    if not done:
        self.reject()
    return self.result()


D.ImportDialog.exec = watched_exec

win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")


def pos_of(path):
    item = win.item_for(path)
    win.tree.expandAll()
    win.tree.scrollToItem(item)
    app.processEvents()
    return win.tree.visualItemRect(item).center()


def drag(paths, pos, drop=True, widget=None):
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    actions, view = Qt.CopyAction | Qt.MoveAction, widget or win.tree.viewport()
    app.sendEvent(view, QDragEnterEvent(pos, actions, data, Qt.LeftButton, Qt.NoModifier))
    move = QDragMoveEvent(pos, actions, data, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(view, move)
    over = win._drop_item
    if not drop:
        return move, over
    event = QDropEvent(QPointF(pos), actions, data, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(view, event)
    return event, over


def finish():
    app.processEvents()
    wait(lambda: win._worker is None and win._task is None)


def source(name, obj, night, cam=CAM, focal=854):
    folder = tmp / name
    return make_fits(folder / "sequence" / obj / "Light" / f"Light_{obj}_{name}.fits", filt="Ha",
                     date_obs=f"{night}T22:00:00", FOCALLEN=focal, **cam), folder


# ------------------------------------------------------------ dónde se puede #
good, good_dir = source("bien", "M42", "2026-12-02")
empty = QPoint(5, win.tree.viewport().height() - 5)
for where, pos, widget in (("la cámara", pos_of(base / "ATR2600C"), None), ("el año", pos_of(session.parent), None),
                           ("la zona vacía", empty, None), ("el buscador", QPoint(5, 5), win.search),
                           ("la cabecera", QPoint(5, 5), win.tree.header().viewport()),
                           ("un botón", QPoint(5, 5), win.btn_expand)):
    event, over = drag([good_dir], pos, drop=False, widget=widget)
    check(over is None and event.isAccepted() and event.dropAction() == Qt.CopyAction,
          f"sobre {where} se puede soltar, sin sesión resaltada")
event, over = drag([good_dir], pos_of(m31), drop=False)
check(over is win.item_for(session) and event.isAccepted() and event.dropAction() == Qt.CopyAction,
      "sobre un objeto: se resalta su sesión y es copia")
check(over.background(0).color().name() == L.DROP_COLOR, "resaltada")
win._highlight_drop(None)

# ------------------------------------------------------------- compatible #
M.save_settings(import_remember=False, import_action=None)
see["yes"] = True
win.tree.collapseAll()
event, _ = drag([good_dir], pos_of(session))
check(event.isAccepted() and event.dropAction() == Qt.CopyAction, "soltar: Qt no mueve nada por su cuenta")
finish()
s = shown[-1]
check(s["page"] == D.PAGE_SUMMARY and s["radios"] and not s["move"] and s["go"], "siempre confirma; copiar por defecto")
for word in ("Session_2026-12-01_T854", "M42", "ATR2600C", "Ha", "Lo que se va a importar"):
    check(word in s["text"], f"la confirmación dice {word}")
check((session / "M42" / "light" / "Ha" / good.name).is_file() and good.is_file(), "copiado, el origen sigue")
check(wait(lambda: win.item_for(session / "M42") is not None), "el árbol lo muestra")
check("Importado en" in win.statusBar().currentMessage(), win.statusBar().currentMessage())
finish()
check(len(asked) == 1 and "Session_2026-12-01_T854" in asked[0][0] and asked[0][1] == QMessageBox.Yes,
      f"pregunta si se quiere ver lo importado, «Sí» por defecto {asked}")
check(chosen() == {str(session / "M42")} and win.item_for(session).isExpanded()
      and win.item_for(session.parent).isExpanded() and win.item_for(base / "ATR2600C").isExpanded(),
      f"sí: elegido el objeto de la sesión, desplegado hasta él {chosen()}")
check(str(session / "M42" / "light" / "Ha" / good.name) in win._rows and win.files.currentItem() is not None,
      "sí: se listan sus archivos")

# repetido y en modo mover (todo se salta, se borra del origen): también se ofrece verlo, y la búsqueda no lo esconde
again, again_dir = source("repetido", "M42", "2026-12-02")
(again_dir / "sequence" / "M42" / "Light" / again.name).rename(again.with_name(good.name))
(again.with_name(good.name)).write_bytes(good.read_bytes())
win.tree.clearSelection()
win.search.setText("M31")
answer.update(move=True)
pos = pos_of(session)
drag([again_dir], pos)
finish()
answer.update(move=False)
check(len(asked) == 2 and chosen() == {str(session / "M42")} and not win.search.text(),
      f"todo saltado: también se muestra {len(asked)} {chosen()}")

# cancelar no toca nada
see["yes"] = False
asked.clear()
shown.clear()
answer.update(confirm=False)
single, single_dir = source("suelto", "M31", "2026-12-01")
drag([single], pos_of(m31))
finish()
check(shown and single.is_file() and not (m31 / "light" / "Ha" / single.name).exists(), "cancelar no importa")
check(not asked, "cancelar no pregunta nada")
answer.update(confirm=True)

# precarga «mover» de Configuración, y mover borra del origen tras verificar
shown.clear()
M.save_settings(import_remember=True, import_action="move")
pos = pos_of(session / "M42")
win.tree.clearSelection()
drag([single], pos)
finish()
check(len(asked) == 1 and not chosen(), f"no: la selección no cambia {chosen()}")
check(shown[-1]["move"] and "Mover" in shown[-1]["button"], f"mover por defecto {shown[-1]['button']}")
check((m31 / "light" / "Ha" / single.name).is_file() and not single.exists(),
      "va al objeto que dice el archivo (no a M42) y se mueve")
M.save_settings(import_remember=False, import_action=None)

# elegir mover en la propia confirmación no cambia el valor por defecto
shown.clear()
answer.update(move=True)
moved, moved_dir = source("mover", "M31", "2026-12-01")
drag([moved_dir], pos_of(session))
finish()
check(shown[-1]["move"] and not moved.exists() and not M.load_settings().get("import_action"), "elegido al confirmar")
answer.update(move=False)

# ---------------------------------------------------------- incompatible #
shown.clear()
other, other_dir = source("otracam", "M45", "2026-12-02", cam={"INSTRUME": "ZWO ASI2600MM Pro"})
drag([other_dir], pos_of(session))
finish()
check(shown[-1]["page"] == D.PAGE_SUMMARY and not shown[-1]["go"] and "otra cámara" in shown[-1]["text"]
      and not (session / "M45").exists() and other.is_file(), "otra cámara: no deja confirmar")

answer.update(confirm=False)
for name, kw, code in (("lejos", {"night": "2026-12-20"}, "session_nights"),
                       ("focal", {"night": "2026-12-02", "focal": 400}, "session_focal")):
    shown.clear()
    _f, folder = source(name, "M45", **kw)
    drag([folder], pos_of(session))
    finish()
    check(code in shown[-1]["warnings"] and shown[-1]["go"], f"{code}: avisa en la confirmación y deja seguir")

shown.clear()
named, named_dir = source("mezcla", "M45", "2026-12-02")
make_fits(named_dir / "a" / "001.fits", filt="Ha", date_obs="2026-12-02T22:00:00", FOCALLEN=854, **CAM)
(named_dir / "roto.fits").write_bytes(b"no es un FITS")
drag([named_dir], pos_of(session))
finish()
check("sin objeto" in shown[-1]["text"] and "unreadable" in shown[-1]["warnings"], "omitidos, en la misma pantalla")

shown.clear()
loose = make_fits(tmp / "a" / "001.fits", filt="Ha", date_obs="2026-12-02T22:00:00", FOCALLEN=854, **CAM)
drag([loose], pos_of(session))
finish()
check(shown[-1]["page"] == D.PAGE_SELECT and loose.is_file(), "solo archivos sin objeto: hay que nombrarlos")

# ------------------------------------------------- fuera de las sesiones #
# como en la zona del diálogo de Importar: lee, queda en la selección y la sesión se elige al final
opened: list = []


def peek_exec(self):
    self.show()
    wait(lambda: self._scan is not None and self._worker is None)
    state = {"session": self.session, "page": self.pages.currentIndex(), "manual": self.btn_manual.isChecked(),
             "keys": len(self.selected_keys())}
    self.btn_next.click()
    wait(lambda: self._worker is None)
    state["next"] = self.pages.currentIndex()
    self.btn_auto.click()
    wait(lambda: self._worker is None)
    state["drives_ready"] = self.btn_refresh.isEnabled()
    opened.append(state)
    self.reject()
    return self.result()


D.ImportDialog.exec = peek_exec
far, far_dir = source("fuera", "M51", "2026-12-05")
for where, pos, widget in (("la cámara", pos_of(base / "ATR2600C"), None), ("el buscador", QPoint(5, 5), win.search)):
    opened.clear()
    event, _ = drag([far_dir], pos, widget=widget)
    check(event.isAccepted() and event.dropAction() == Qt.CopyAction, f"{where}: copia")
    finish()
    check(opened == [{"session": None, "page": D.PAGE_SELECT, "manual": True, "keys": 1,
                      "next": D.PAGE_SUMMARY, "drives_ready": True}], f"{where}: importa como en el diálogo {opened}")
check(far.is_file() and not win.search.text(), "cancelar no toca nada; el buscador no se queda la ruta")

# ------------------------------------------------------- varias sesiones #
newer = base / "ATR2600C" / "2026" / "Session_2026-12-20_T854"
new = make_fits(newer / "NGC1" / "light" / "Ha" / "Light_NGC1.fits", filt="Ha", date_obs="2026-12-20T22:00:00", **CAM)
win.rescan()
finish()
got = win._imported_session([new, m31 / "light" / "Ha" / "Light_M31_1.fits"])
check(got == (newer, [new]), f"con varias sesiones, la de fecha más reciente {got}")
check(win._imported_session([base / "00_MASTER_CALIBRATION" / "x.fits"]) == (None, []), "solo calibración: ninguna")
win.tree.clearSelection()
win.search.setText("M31")
win._reveal = [new]
win._show_imported()
check(chosen() == {str(newer / "NGC1")} and not win.search.text() and str(new) in win._rows,
      f"la búsqueda no esconde lo importado {chosen()}")

win.close()
print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
