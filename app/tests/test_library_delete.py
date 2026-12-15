"""Biblioteca: orden y colores del árbol, columnas del listado, «Abrir ubicación» y envío a la Papelera (núcleo y
ventana offscreen). Librería sintética en una carpeta temporal; la Papelera real se sustituye por una carpeta.

Uso: python tests/test_library_delete.py <carpeta_app> [carpeta_capturas]
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits                         # noqa: E402
from astro_library import analysis_cache as ac         # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import file_organizer as fo         # noqa: E402
from astro_library import i18n                         # noqa: E402
from astro_library import library as lib               # noqa: E402
from astro_library import library_delete as ld         # noqa: E402
from astro_library import recycle_bin as rb            # noqa: E402

fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


tmp = Path(tempfile.mkdtemp(prefix="fo_delete_"))
bin_dir = tmp / "papelera"
bin_dir.mkdir()
sent = []


def fake_trash(path):
    sent.append(Path(path))
    shutil.move(path, bin_dir / f"{len(sent)}_{Path(path).name}")


fo.send2trash = fake_trash
fo._windows_trash_is_safe = lambda: True

base = tmp / "libreria"
session = base / "ASI533MC" / "2026" / "Session_2026-01-18_Askar"
m41 = session / "M41"
m47 = session / "M47"
names = []
for i in range(3):
    names.append(make_fits(m41 / "light" / "Ha" / f"Light_M41_Ha_300s_{i}_largo.fits", filt="Ha", naxis=(120, 80)))
extra = make_fits(m41 / "light" / "OIII" / "Light_M41_1.fits", filt="OIII", exp=120)
make_fits(m41 / "stacked" / "master.fits")
make_fits(m41 / "processed" / "final.fits")
make_fits(m47 / "light" / "Ha" / "Light_M47_1.fits", filt="Ha")
make_fits(session / "Flats" / "Flat_1.fits", imagetyp="Flat")
make_fits(session / "Procesados" / "x.fits")
make_fits(session / "AAA_otra" / "y.fits")


def entry(root, path):
    return {"rel_path": path.relative_to(root).as_posix(), "name": path.name, "size": path.stat().st_size,
            "state": {"useful": True, "manual": True, "source": "user"}}


def write_session():
    files = names + [extra]
    (m41 / ac.SESSION_FILENAME).write_text(json.dumps({
        "format": ac.SESSION_FORMAT, "session": {"layout": "organized"}, "otro": 7,
        "frames": [entry(m41, p) for p in files],
        "ignore_overrides": {"light/Ha/" + names[0].name: {"action": "frame"}}}), encoding="utf-8")


def rels():
    data = json.loads((m41 / ac.SESSION_FILENAME).read_text(encoding="utf-8"))
    return sorted(e["rel_path"] for e in data["frames"]), data


write_session()

# ------------------------------------------------------------------ núcleo #
cols = lib.frame_columns(names[0])
check((cols.filter, cols.exptime, cols.width, cols.height) == ("Ha", 300.0, 120, 80), f"encabezado {cols}")
check(lib.frame_columns(tmp / "no_hay.fits").width == 0, "archivo ilegible → vacío")

check(not ld.plan_delete([base, base / "library.db", base / "_catalog", base / "_catalog" / "library.db",
                          tmp, base.parent], base).targets,
      "ni la raíz, ni library.db, ni nada fuera de la librería")
plan = ld.plan_delete([names[0], m41 / "light", m41 / "light" / "Ha"], base)
check(plan.targets == [m41 / "light"] and plan.files == 4 and not plan.objects, f"anidadas {plan.targets} {plan.files}")
plan = ld.plan_delete([session], base)
check(sorted(plan.objects) == ["M41"] and plan.calibration, f"aviso de objetos y calibración {plan.objects}")

# un fallo de la Papelera no borra ni toca el JSON
before = (m41 / ac.SESSION_FILENAME).read_bytes()


def broken(_path):
    raise OSError("sin papelera")


fo.send2trash = broken
rep = ld.delete(ld.plan_delete([names[0]], base))
check(rep.errors and not rep.deleted and names[0].is_file() and (m41 / ac.SESSION_FILENAME).read_bytes() == before,
      "si la Papelera falla no se borra nada")
if sys.platform.startswith("win"):
    fo.send2trash = fake_trash
    fo._windows_trash_is_safe = lambda: False
    rep = ld.delete(ld.plan_delete([names[0]], base))
    check(rep.errors and names[0].is_file() and not sent, "sin pywin32 no se borra")
    fo._windows_trash_is_safe = lambda: True
fo.send2trash = fake_trash

rep = ld.delete(ld.plan_delete([names[0]], base))
left, data = rels()
check(rep.deleted == [names[0]] and not names[0].exists() and not rep.errors, "archivo a la Papelera")
check(len(left) == 3 and names[0].name not in " ".join(left) and data["otro"] == 7
      and data["ignore_overrides"] == {}, f"JSON coherente {left}")
rep = ld.delete(ld.plan_delete([m41 / "light" / "Ha"], base))
check(rels()[0] == ["light/OIII/Light_M41_1.fits"], f"borrar carpeta poda sus entradas {rels()[0]}")

# En Windows pide reciclar no basta: en red, unidad extraíble, Papelera desactivada o llena borraría para siempre
if sys.platform.startswith("win"):
    sent.clear()
    probe = make_fits(tmp / "sonda.fits")


    def facts(**kw):
        values = dict(drive_type=rb.DRIVE_FIXED, has_bin=True, disabled=False, capacity=10 ** 9)
        values.update(kw)
        return lambda _root: rb.VolumeFacts(**values)


    check(rb.blocker(probe, facts()) is None, "unidad fija con Papelera: se puede")
    for label, kw in (("extraíble", {"drive_type": 2}), ("de red", {"drive_type": 4}), ("sin Papelera", {"has_bin": False}),
                      ("desactivada", {"disabled": True}), ("no cabe", {"capacity": 10})):
        check(rb.blocker(probe, facts(**kw)), f"se rechaza: {label}")
    check(rb.blocker("\\equipo\recurso\toma.fits", facts()), "ruta UNC rechazada sin consultar la unidad")
    check(rb.blocker(probe) is None, "la unidad temporal real admite Papelera")
    original = rb.blocker
    rb.blocker = lambda _path: "sin papelera"
    try:
        fo.send_to_trash(probe)
        check(False, "send_to_trash respeta el bloqueo")
    except OSError:
        check(probe.is_file() and not sent, "send_to_trash respeta el bloqueo")
    rb.blocker = original
    check(rb.default_capacity(40 * 1024 ** 3) == 4 * 1024 ** 3, "capacidad por defecto")

# ----------------------------------------------------------------- ventana #
shutil.rmtree(base)
sent.clear()
names = [make_fits(m41 / "light" / "Ha" / f"Light_M41_Ha_300s_{i}_largo.fits", filt="Ha", naxis=(120, 80))
         for i in range(3)]
extra = make_fits(m41 / "light" / "OIII" / "Light_M41_1.fits", filt="OIII", exp=120)
make_fits(m41 / "stacked" / "master.fits")
make_fits(m41 / "processed" / "final.fits")
make_fits(m47 / "light" / "Ha" / "Light_M47_1.fits", filt="Ha")
make_fits(session / "Flats" / "Flat_1.fits", imagetyp="Flat")
make_fits(session / "Procesados" / "x.fits")
make_fits(session / "AAA_otra" / "y.fits")
write_session()

from PySide6.QtCore import Qt                            # noqa: E402
from PySide6.QtWidgets import QApplication, QHeaderView, QMessageBox   # noqa: E402

app = QApplication.instance() or QApplication([])
from astro_library import main as M, library_window as L   # noqa: E402

M.SETTINGS_PATH = tmp / "settings.json"                 # no tocar los ajustes reales
M.apply_dark_theme(app)


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def idle(win):
    return win._worker is None and win._task is None and win.scan is not None and not win.reading_headers


def children(item):
    return [item.child(i).text(0) for i in range(item.childCount())]


def row(win, name):
    return next(win.files.topLevelItem(i) for i in range(win.files.topLevelItemCount())
                if win.files.topLevelItem(i).text(0) == name)


for lang in ("es", "en"):
    i18n.set_language(lang)
    win = L.LibraryWindow(str(base))
    win.resize(2100, 760)
    win.show()
    check(wait(lambda: idle(win)), f"[{lang}] escaneo")
    order = children(win.item_for(session))
    check(order == ["Flats", "Procesados", "AAA_otra", "M41", "M47"], f"[{lang}] orden de la sesión {order}")

    def style(path):
        item = win.item_for(path)
        return item.foreground(0).color().name(), item.font(0).bold()

    check(style(session / "Flats") == ("#7cc4ff", True), f"[{lang}] Flats {style(session / 'Flats')}")
    check(style(session / "Procesados") == ("#c9a6ff", True), f"[{lang}] Procesados")
    check(style(m41 / "processed") == ("#c9a6ff", True), f"[{lang}] processed")
    check(style(m41 / "stacked") == ("#a0a8ff", True), f"[{lang}] stacked")

    win.btn_collapse.click()
    check(not win.item_for(session).isExpanded(), f"[{lang}] contraer todo")
    win.btn_expand.click()
    check(win.item_for(m41 / "light" / "Ha") is not None and win.item_for(m41).isExpanded()
          and win.item_for(session / "Flats").isExpanded(), f"[{lang}] expandir todo")

    win.item_for(m41 / "light" / "Ha").setSelected(True)
    check(wait(lambda: idle(win)), f"[{lang}] encabezados leídos")
    head = [win.files.headerItem().text(i) for i in range(win.files.columnCount())]
    want = ["Archivo", "Filtro", "Duración", "Tamaño", "Resolución", "Fecha"] if lang == "es" else \
        ["File", "Filter", "Exposure", "Size", "Resolution", "Date"]
    check(head == want, f"[{lang}] columnas {head}")
    first = win.files.topLevelItem(0)
    check((first.text(1), first.text(2), first.text(4)) == ("Ha", "300 s", "120 × 80"),
          f"[{lang}] fila {[first.text(i) for i in range(6)]}")
    h = win.files.header()
    app.processEvents()
    check(all(h.sectionSize(i) >= win.files.sizeHintForColumn(i) for i in range(6))
          and not h.stretchLastSection(), f"[{lang}] columnas al contenido")
    app.processEvents()
    sizes = win.splitter.sizes()
    used = sum(h.sectionSize(i) for i in range(6))
    check(used <= sizes[1] <= used + 40 and sizes[2] >= L.PREVIEW_MIN,
          f"[{lang}] el sobrante va a la vista previa: columnas {used}, paneles {sizes}")
    win.resize(2400, 760)
    app.processEvents()
    app.processEvents()
    grown = win.splitter.sizes()
    check(grown[1] <= used + 40 and grown[2] > sizes[2], f"[{lang}] al agrandar crece la vista previa {grown}")

    menu = win.context_menu_for(win.files, first)
    texts = [a.text() for a in menu.actions()]
    texts = [t for t in texts if t]                            # sin separadores
    check([texts[0], texts[1], texts[-1]] == (["Abrir ubicación", "Importar a esta sesión…", "Enviar a la Papelera…"]
                                              if lang == "es" else
                                              ["Open location", "Import into this session…", "Move to Trash…"])
          and len(texts) == 8, f"[{lang}] menú {texts}")
    opened = []
    real = fo.reveal_in_file_manager
    fo.reveal_in_file_manager = lambda p: opened.append(p)
    menu.actions()[0].trigger()
    fo.reveal_in_file_manager = real
    check(opened == [first.data(0, L.PATH_ROLE)], f"[{lang}] Abrir ubicación {opened}")
    if OUT:
        win.resize(1500, 760)
        app.processEvents()
        app.processEvents()
        win.grab().save(str(OUT / f"library_delete_{lang}.png"))
    win.close()
    app.processEvents()

check(fo.reveal_command(m41, "win32") == f'explorer "{m41}"', "Windows abre el contenido de la carpeta")
check(fo.reveal_command(m41, "darwin") == ["open", str(m41)], "Mac abre el contenido de la carpeta")
check(fo.reveal_command(extra, "win32") == f'explorer /select,"{extra}"'
      and fo.reveal_command(extra, "darwin") == ["open", "-R", str(extra)], "un archivo se muestra seleccionado")
check(fo.reveal_command(m41, "linux") == ["xdg-open", str(m41)]
      and fo.reveal_command(extra, "linux") == ["xdg-open", str(extra.parent)], "Linux abre la carpeta")

i18n.set_language("es")
win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: idle(win)), "escaneo para borrar")
answers = []
win._confirm_delete = lambda title, plan: answers.pop(0)
win.item_for(m41 / "light" / "Ha").setSelected(True)
check(wait(lambda: idle(win)), "listado")

# Supr en el listado: cancelar y confirmar
from PySide6.QtTest import QTest                          # noqa: E402

win.activateWindow()
victim = win.files.topLevelItem(0)
victim_path = Path(victim.data(0, L.PATH_ROLE))
win.files.setCurrentItem(victim)
win.files.setFocus()
app.processEvents()
answers.append(False)
QTest.keyClick(win.files, Qt.Key_Delete)
app.processEvents()
check(not answers and victim_path.is_file() and not sent, "Supr + cancelar: no se borra")
answers.append(True)
QTest.keyClick(win.files, Qt.Key_Delete)
check(wait(lambda: not victim_path.exists()) and wait(lambda: idle(win)), "Supr + confirmar: a la Papelera")
check(win.files.topLevelItemCount() == 2 and win.item_for(m41).text(1) == "3", "listado y conteos al día")
check(len(rels()[0]) == 3, "JSON al día")

# Supr sobre carpetas del árbol
win.tree.clearSelection()
win.item_for(m47).setSelected(True)
win.activateWindow()
win.tree.setFocus()
app.processEvents()
text = win.delete_text(ld.plan_delete([m47], base))
check("M47/" in text and "1 archivo" in text, f"resumen: {text!r}")
answers.append(True)
QTest.keyClick(win.tree, Qt.Key_Delete)
check(wait(lambda: not m47.exists()) and wait(lambda: idle(win)), "carpeta de objeto a la Papelera")
check(win.item_for(m47) is None and children(win.item_for(session))[-1] == "M41", "árbol al día")

import sqlite3                                            # noqa: E402

con = sqlite3.connect(base / "_catalog" / "library.db")
objects = sorted(r[0] for r in con.execute("SELECT name FROM objects"))
con.close()
check("M47" not in objects and "M41" in objects, f"library.db al día {objects}")
win.close()
app.processEvents()
shutil.rmtree(tmp, ignore_errors=True)

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
