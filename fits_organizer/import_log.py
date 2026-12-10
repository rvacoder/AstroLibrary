"""
import_log.py
=============

Registro de cada importación y «Deimportar» (deshacer la última).

Cada importación escribe ``<base>/_Importaciones/importacion_AAAAMMDD-HHMMSS.json`` con el origen y destino de cada
archivo, sus tamaños y fechas, el modo (copiar / mover) y una foto de las carpetas de destino antes de importar.
``undo_import`` lo usa para dejar la carpeta base (y, si se movió, el origen) como estaban.

Reglas de seguridad al deshacer:
- Solo se borran archivos que el registro dice que creó la importación y que siguen con el mismo tamaño y fecha
  (también si ORGANIZE FILES los movió dentro del objeto). Nada de lo que el usuario creó o cambió después.
- Una copia solo se borra si el original sigue en el origen: nunca desaparece la única copia.
- Si se movió, cada archivo vuelve a su ruta original, verificado byte a byte; nunca se sobrescribe.
- Si falta la unidad de origen no se hace nada.

Este módulo no depende de Qt. Las funciones largas aceptan ``progress(hechos, total, mensaje)`` y ``cancelled()``.
"""

from __future__ import annotations

import filecmp
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .analysis_cache import SESSION_FILENAME
from .fits_processor import FITS_EXTENSIONS
from .i18n import plural, tr

LOG_DIR = "_Importaciones"
LOG_FORMAT = "fits-organizer-import"
CALIB_TREE = "_Calibracion"                      # = importer.CALIB_DIR
ACTION_COPY, ACTION_MOVE = "copy", "move"
ST_RUNNING, ST_DONE, ST_CANCELLED, ST_PARTIAL, ST_UNDONE = "running", "done", "cancelled", "partial", "undone"


def _noop_progress(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


def volume_id(path) -> Optional[int]:
    """Número de serie del volumen (Windows): evita devolver archivos a otra unidad que tome la misma letra."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        serial = ctypes.c_uint32(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(      # type: ignore[attr-defined]
            Path(path).anchor, None, 0, ctypes.byref(serial), None, None, None, 0)
        return int(serial.value) if ok else None
    except Exception:  # noqa: BLE001
        return None


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _walk_tree(base: Path, tree: str) -> tuple[list[str], dict]:
    """(carpetas, {archivo: [tamaño, mtime_ns]}) bajo ``base/tree``, rutas relativas a la base en formato POSIX."""
    dirs: list[str] = []
    files: dict = {}
    top = base / tree
    if not top.is_dir():
        return dirs, files
    for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        dirs.append(Path(dirpath).relative_to(base).as_posix())
        for n in filenames:
            p = Path(dirpath) / n
            try:
                st = p.stat()
            except OSError:
                continue
            files[p.relative_to(base).as_posix()] = [st.st_size, st.st_mtime_ns]
    return dirs, files


class ImportJournal:
    """Registro de una importación en curso (lo rellena ``importer.execute_plan``)."""

    def __init__(self):
        self.path: Optional[Path] = None
        self.data: dict = {}
        self.base: Optional[Path] = None

    def start(self, base: Path, move: bool, object_dirs: list, trees: list) -> None:
        """Foto de las carpetas de destino antes de escribir nada y creación del registro.
        ``trees``: carpetas de primer nivel (cámaras) en las que se va a escribir."""
        self.base = Path(base)
        folder = self.base / LOG_DIR
        folder.mkdir(exist_ok=True)
        now = datetime.now()
        stamp = now.strftime("%Y%m%d-%H%M%S")
        path, k = folder / f"importacion_{stamp}.json", 1
        while path.exists():
            path, k = folder / f"importacion_{stamp}_{k}.json", k + 1
        trees = sorted(trees)
        objects = sorted({Path(d).relative_to(self.base).as_posix() for d in object_dirs})
        dirs: list = []
        files: dict = {}
        for tree in trees:
            d, f = _walk_tree(self.base, tree)
            dirs += d
            files.update(f)
        self.data = {"format": LOG_FORMAT, "version": 1, "started": now.isoformat(timespec="seconds"),
                     "finished": None, "action": ACTION_MOVE if move else ACTION_COPY, "base": str(self.base),
                     "status": ST_RUNNING, "trees": trees, "object_dirs": objects,
                     "snapshot": {"dirs": dirs, "files": files}, "volumes": {}, "files": []}
        self.path = path
        _write_json(path, self.data)

    def add(self, source: Path, source_root: Optional[Path], dest: Path, size: int, created: bool,
            kind: str, obj: Optional[str]) -> None:
        """Anota un archivo ya verificado en destino (en modo mover, **antes** de borrarlo del origen)."""
        st_src = Path(source).stat()
        st_dst = Path(dest).stat()
        root = Path(source_root or Path(source).parent)
        if str(root) not in self.data["volumes"]:
            self.data["volumes"][str(root)] = volume_id(root)
        self.data["files"].append({
            "source": str(source), "source_root": str(root), "dest": Path(dest).relative_to(self.base).as_posix(),
            "size": size, "source_mtime_ns": st_src.st_mtime_ns, "dest_mtime_ns": st_dst.st_mtime_ns,
            "created": bool(created), "kind": kind, "object": obj})
        _write_json(self.path, self.data)

    def finish(self, cancelled: bool) -> None:
        """Cierra el registro; si no se escribió ni se borró nada, lo quita (no hay nada que deshacer)."""
        if self.path is None:
            return
        move = self.data["action"] == ACTION_MOVE
        if not any(e["created"] or move for e in self.data["files"]):
            self.path.unlink(missing_ok=True)
            self.path = None
            try:
                (self.base / LOG_DIR).rmdir()
            except OSError:
                pass
            return
        self.data["status"] = ST_CANCELLED if cancelled else ST_DONE
        self.data["finished"] = datetime.now().isoformat(timespec="seconds")
        _write_json(self.path, self.data)


def read_log(path) -> Optional[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != LOG_FORMAT or not isinstance(data.get("files"), list):
        return None
    return data


def _object_dirs(data: dict) -> list:
    """Carpetas de objeto (relativas) de un registro; los antiguos las llevaban en ``trees``."""
    found = data.get("object_dirs")
    return found if found is not None else [t for t in data["trees"] if t != CALIB_TREE]


def last_import(base) -> Optional[Path]:
    """Registro de la última importación sin deshacer en ``base`` (o ``None``)."""
    folder = Path(base) / LOG_DIR
    best = None
    try:
        candidates = list(folder.glob("importacion_*.json"))
    except OSError:
        return None
    for p in candidates:
        data = read_log(p)
        if data and data.get("status") != ST_UNDONE:
            key = (str(data.get("started", "")), p.stat().st_mtime_ns)
            if best is None or key > best[0]:
                best = (key, p)
    return best[1] if best else None


def rename_paths(base, mapping: dict) -> None:
    """Tras renombrar carpetas (``{ruta relativa vieja: nueva}``), pone al día los registros de importación."""
    def moved(rel: str) -> str:
        for old, new in mapping.items():
            if rel == old or rel.startswith(old + "/"):
                return new + rel[len(old):]
        return rel

    for path in (Path(base) / LOG_DIR).glob("importacion_*.json"):
        data = read_log(path)
        if data is None:
            continue
        before = json.dumps(data, sort_keys=True)
        for entry in data["files"]:
            entry["dest"] = moved(entry["dest"])
        if "object_dirs" in data:
            data["object_dirs"] = [moved(d) for d in data["object_dirs"]]
        snapshot = data.get("snapshot") or {}
        if snapshot:
            snapshot["dirs"] = [moved(d) for d in snapshot.get("dirs", [])]
            snapshot["files"] = {moved(k): v for k, v in snapshot.get("files", {}).items()}
        if json.dumps(data, sort_keys=True) != before:
            _write_json(path, data)


@dataclass
class UndoPlan:
    path: Path
    base: Path
    move: bool
    started: str
    files: int = 0                       # copias a borrar (copiar) o archivos a devolver (mover)
    total_bytes: int = 0
    objects: list = field(default_factory=list)
    object_dirs: list = field(default_factory=list)
    sources: list = field(default_factory=list)      # carpetas de origen
    blockers: list = field(default_factory=list)     # textos: no se hace nada
    problems: list = field(default_factory=list)     # textos: esos archivos se quedarán como están


@dataclass
class UndoReport:
    restored: int = 0            # devueltos al origen (mover)
    deleted: int = 0             # borrados de la librería
    moved_back: int = 0          # tomas anteriores que ORGANIZE movió y vuelven a su sitio
    dirs_removed: int = 0
    errors: list = field(default_factory=list)
    cancelled: bool = False

    def lines(self) -> list[str]:
        out = []
        if self.restored:
            out.append(plural(self.restored, "{n} archivo devuelto al origen", "{n} archivos devueltos al origen",
                              "{n} file returned to the source", "{n} files returned to the source"))
        out.append(plural(self.deleted, "{n} archivo quitado de la librería",
                          "{n} archivos quitados de la librería",
                          "{n} file removed from the library", "{n} files removed from the library"))
        if self.moved_back:
            out.append(plural(self.moved_back, "{n} toma anterior devuelta a su sitio",
                              "{n} tomas anteriores devueltas a su sitio",
                              "{n} earlier frame moved back", "{n} earlier frames moved back"))
        if self.errors:
            out.append(plural(len(self.errors), "{n} problema", "{n} problemas", "{n} problem", "{n} problems"))
        if self.cancelled:
            out.append(tr("Cancelado: puedes volver a pulsar Deimportar para terminar.",
                          "Cancelled: press Undo import again to finish."))
        return out


class _Locator:
    """Busca un archivo importado donde esté ahora: en su ruta o movido por ORGANIZE dentro de su carpeta."""

    def __init__(self, base: Path, trees: list):
        self.base = base
        self.index: dict = {}
        for tree in trees:
            for rel, (size, mtime) in _walk_tree(base, tree)[1].items():
                self.index.setdefault((size, mtime), []).append(rel)

    def find(self, rel: str, size: int, mtime_ns: int) -> Optional[str]:
        hits = self.index.get((size, mtime_ns), [])
        if rel in hits:
            return rel
        tree = rel.split("/")[0]
        stem = Path(rel).stem
        for h in sorted(hits):
            if h.split("/")[0] == tree and Path(h).stem.startswith(stem):
                return h
        return None


def _source_ready(data: dict, entry: dict) -> bool:
    root = Path(entry["source_root"])
    if not root.is_dir():
        return False
    want = data.get("volumes", {}).get(entry["source_root"])
    return want is None or volume_id(root) == want


def plan_undo(path) -> UndoPlan:
    """Qué hará «Deimportar» con ese registro. No modifica nada."""
    data = read_log(path)
    if data is None:
        plan = UndoPlan(Path(path), Path(path).parent.parent, False, "")
        plan.blockers.append(tr("No se puede leer el registro de la importación.", "The import record cannot be read."))
        return plan
    base = Path(path).parent.parent
    move = data.get("action") == ACTION_MOVE
    plan = UndoPlan(Path(path), base, move, str(data.get("started", "")))
    locator = _Locator(base, data["trees"])
    missing_roots: set = set()
    seen: set = set()
    for e in data["files"]:
        if e.get("object") and e["object"] not in plan.objects:
            plan.objects.append(e["object"])
        if e["source_root"] not in plan.sources:
            plan.sources.append(e["source_root"])
        if not (move or e["created"]):
            continue
        if not _source_ready(data, e):
            missing_roots.add(e["source_root"])
            continue
        src = Path(e["source"])
        found = locator.find(e["dest"], e["size"], e["dest_mtime_ns"])
        if move:
            if not src.exists() and found is None:
                plan.problems.append(tr("{n}: ya no está en la librería (o cambió); no se puede devolver",
                                        "{n}: no longer in the library (or changed); it cannot be returned",
                                        n=src.name))
                continue
        else:
            if found is None:
                if (base / e["dest"]).exists():
                    plan.problems.append(tr("{n}: cambió después de importar; se conserva",
                                            "{n}: changed after the import; kept", n=src.name))
                continue
            if not src.is_file() or src.stat().st_size != e["size"]:
                plan.problems.append(tr("{n}: el original ya no está en el origen; la copia se conserva",
                                        "{n}: the original is no longer on the source; the copy is kept", n=src.name))
                continue
        if e["source"] not in seen:
            seen.add(e["source"])
            plan.files += 1
            plan.total_bytes += e["size"]
    plan.object_dirs = [base / t for t in _object_dirs(data)]
    for root in sorted(missing_roots):
        plan.blockers.append(tr("No está disponible el origen {r}. Conecta la misma unidad y vuelve a intentarlo.",
                                "The source {r} is not available. Plug in the same drive and try again.", r=root))
    return plan


def _restore_source(current: Path, entry: dict) -> None:
    """Copia ``current`` de vuelta a la ruta original (``.part``, comparación byte a byte, sin sobrescribir)."""
    src = Path(entry["source"])
    src.parent.mkdir(parents=True, exist_ok=True)
    part = src.with_name(src.name + ".part")
    try:
        shutil.copyfile(current, part)
        with open(part, "rb+") as fh:
            os.fsync(fh.fileno())
        if not filecmp.cmp(current, part, shallow=False):
            raise OSError(tr("la copia devuelta no coincide", "the returned copy does not match"))
        if src.exists():
            raise OSError(tr("ya existe un archivo con ese nombre", "a file with that name already exists"))
        os.rename(part, src)
        try:
            os.utime(src, ns=(entry["source_mtime_ns"], entry["source_mtime_ns"]))
        except OSError:
            pass
    finally:
        if part.exists():
            part.unlink()


def _clean_sessions(base: Path, data: dict, gone: set, renamed: dict) -> None:
    """Quita del JSON de sesión de cada objeto las tomas deshechas (y borra el JSON si lo creó este análisis y
    no queda ninguna toma). ``gone`` / ``renamed`` son rutas relativas a la base."""
    before = data["snapshot"]["files"]
    for tree in _object_dirs(data):
        path = base / tree / SESSION_FILENAME
        if not path.is_file():
            continue
        has_fits = any(Path(r).suffix.lower() in FITS_EXTENSIONS for r in _walk_tree(base, tree)[1])
        if f"{tree}/{SESSION_FILENAME}" not in before and not has_fits:
            path.unlink()
            (base / tree / "fits_organizer_all.json").unlink(missing_ok=True)
            continue
        try:
            sess = json.loads(path.read_text(encoding="utf-8"))
            frames = sess["frames"]
        except (OSError, ValueError, KeyError, TypeError):
            continue                    # JSON ilegible: no se toca
        prefix = tree + "/"
        local_gone = {r[len(prefix):] for r in gone if r.startswith(prefix)}
        local_new = {a[len(prefix):]: b[len(prefix):] for a, b in renamed.items() if a.startswith(prefix)}
        kept = [e for e in frames if e.get("rel_path") not in local_gone]
        changed = len(kept) != len(frames)
        for e in kept:
            if e.get("rel_path") in local_new:
                e["rel_path"] = local_new[e["rel_path"]]
                changed = True
        overrides = sess.get("ignore_overrides")
        if isinstance(overrides, dict):
            for r in local_gone & set(overrides):
                del overrides[r]
                changed = True
        if changed:
            sess["frames"] = kept
            _write_json(path, sess)


def undo_import(path, progress: Callable = _noop_progress, cancelled: Callable = _never) -> UndoReport:
    """Deshace la importación del registro ``path``. Se puede repetir si queda a medias."""
    rep = UndoReport()
    plan = plan_undo(path)
    if plan.blockers:
        rep.errors.extend(plan.blockers)
        return rep
    data = read_log(path)
    base, move = plan.base, plan.move
    locator = _Locator(base, data["trees"])
    entries = data["files"]
    total = len(entries)

    # 1) mover: devolver al origen todo lo que se borró de allí
    keep: set = set()                   # destinos que no se pueden borrar
    for i, e in enumerate(entries):
        if cancelled():
            rep.cancelled = True
            break
        src = Path(e["source"])
        progress(i, total, tr("Deshaciendo {name}", "Undoing {name}", name=src.name))
        found = locator.find(e["dest"], e["size"], e["dest_mtime_ns"])
        try:
            if move:
                if not src.exists():
                    if found is None:
                        rep.errors.append(tr("{n}: ya no está en la librería (o cambió); no se puede devolver",
                                             "{n}: no longer in the library (or changed); it cannot be returned",
                                             n=src.name))
                        continue
                    _restore_source(base / found, e)
                    rep.restored += 1
                elif found is not None and not filecmp.cmp(src, base / found, shallow=False):
                    keep.add(found)
                    rep.errors.append(tr("{n}: en el origen hay otro archivo con ese nombre; no se toca ninguno",
                                         "{n}: another file with that name is on the source; neither is touched",
                                         n=src.name))
            elif e["created"]:
                if found is None:
                    if (base / e["dest"]).exists():
                        rep.errors.append(tr("{n}: cambió después de importar; se conserva",
                                             "{n}: changed after the import; kept", n=src.name))
                elif not src.is_file() or src.stat().st_size != e["size"]:
                    keep.add(found)
                    rep.errors.append(tr("{n}: el original ya no está en el origen; la copia se conserva",
                                         "{n}: the original is no longer on the source; the copy is kept", n=src.name))
        except OSError as exc:
            if found is not None:
                keep.add(found)
            rep.errors.append(f"{src.name}: {exc}")

    # 2) borrar de la base lo que creó la importación y ya está a salvo en el origen
    gone: set = set()
    if not rep.cancelled:
        for e in entries:
            if not e["created"]:
                continue
            found = locator.find(e["dest"], e["size"], e["dest_mtime_ns"])
            src = Path(e["source"])
            if found is None or found in keep or not src.is_file() or src.stat().st_size != e["size"]:
                continue
            try:
                (base / found).unlink()
                rep.deleted += 1
                gone.add(found)
            except FileNotFoundError:
                pass
            except OSError as exc:
                rep.errors.append(f"{Path(found).name}: {exc}")

    # 3) tomas que ya estaban antes y ORGANIZE movió: a su sitio
    renamed: dict = {}
    if not rep.cancelled:
        now = _Locator(base, data["trees"])
        before = data["snapshot"]["files"]
        for rel, (size, mtime) in before.items():
            if Path(rel).suffix.lower() not in FITS_EXTENSIONS or (base / rel).exists():
                continue
            found = now.find(rel, size, mtime)
            if found is None or found in before:
                continue
            try:
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                os.rename(base / found, base / rel)
                renamed[found] = rel
                rep.moved_back += 1
            except OSError as exc:
                rep.errors.append(f"{Path(rel).name}: {exc}")

        # 4) sesiones y 5) carpetas vacías que no existían antes
        _clean_sessions(base, data, gone, renamed)
        old_dirs = set(data["snapshot"]["dirs"])
        new_dirs: list = []
        for tree in data["trees"]:
            new_dirs += [d for d in _walk_tree(base, tree)[0] if d not in old_dirs]
        for d in sorted(set(new_dirs), key=lambda x: -x.count("/")):
            try:
                (base / d).rmdir()          # solo si está vacía
                rep.dirs_removed += 1
            except OSError:
                pass

    data["status"] = ST_PARTIAL if rep.errors or rep.cancelled else ST_UNDONE
    data["undo"] = {"time": datetime.now().isoformat(timespec="seconds"), "restored": rep.restored,
                    "deleted": rep.deleted, "moved_back": rep.moved_back, "errors": rep.errors}
    try:
        _write_json(Path(path), data)
    except OSError as exc:
        rep.errors.append(str(exc))
    progress(total, total, tr("Deimportación terminada", "Undo import finished"))
    return rep
