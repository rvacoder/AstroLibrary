"""Idiomas español / inglés (i18n.py) — pedido 2026-12-09.

1. Ningún literal en español fuera de ``tr(es, en)`` / ``plural(...)`` en el código de la app (heurística:
   acentos, ¿¡ o palabras españolas frecuentes; se saltan docstrings, comentarios, las líneas con
   ``# i18n: ok`` y los bloques entre ``# i18n: off`` / ``# i18n: on``).
2. Cada ``tr`` / ``plural`` tiene sus dos idiomas con los mismos marcadores ``{…}``.
3. Idioma del sistema → es / en (otro → inglés); motivos de rechazo con código, traducidos en los dos idiomas,
   y migración de los motivos en español de JSON antiguos.
Sin Qt ni FITS. Uso: python tests/test_i18n.py <carpeta_app>
"""
import ast
import re
import string
import sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))

SPANISH = re.compile(
    r"[áéíóúñÁÉÍÓÚÑ¿¡]|\b(de|del|la|las|los|el|con|sin|para|por|una|que|toma|tomas|filtro|filtros|carpeta|"
    r"archivo|archivos|cancelar|aceptar|guardar|cerrar|abrir|salir|nivel|mediana|todas|todos|ninguna|ninguno|"
    r"aceptadas?|rechazadas?|papelera|listo|buscando|leyendo|moviendo|analizando|recargar|limpiar|ignorad[oa]s?|"
    r"estrellas|fondo|ruido|equipo|seeing|guiado|cámara|focal|pixel|píxel|valor|origen|usar|perfil|"
    r"restablecer|aplicar|omitir|crear|confirmar|revisar|marca|manual|automático|siguiente|anterior)\b",
    re.IGNORECASE)
# Palabras que también son inglés / técnicas: no bastan solas para marcar un texto
NEUTRAL_ONLY = re.compile(r"^\W*(seeing|pixel|focal|manual|origen|filtro)?\W*$", re.IGNORECASE)
TR_FUNCS = {"tr", "plural"}
SKIP_FILES = {"i18n.py"}


def _is_docstring(node, parents) -> bool:
    p = parents.get(node)
    if isinstance(p, ast.Expr):
        gp = parents.get(p)
        body = getattr(gp, "body", None)
        return isinstance(body, list) and body and body[0] is p
    return False


def scan_file(path: Path) -> list[str]:
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines()
    tree = ast.parse(src)
    parents = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            parents[ch] = node
    inside_tr = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if fn in TR_FUNCS:
                for sub in ast.walk(node):
                    inside_tr.add(sub)
    off = set()                     # líneas entre «# i18n: off» y «# i18n: on» (tablas de datos)
    skipping = False
    for i, ln in enumerate(lines, 1):
        if "# i18n: off" in ln:
            skipping = True
        elif "# i18n: on" in ln:
            skipping = False
        if skipping:
            off.add(i)
    bad = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if node in inside_tr or _is_docstring(node, parents):
            continue
        text = node.value
        if not SPANISH.search(text) or NEUTRAL_ONLY.match(text):
            continue
        stmt = node
        while stmt in parents and not isinstance(stmt, ast.stmt):
            stmt = parents[stmt]
        first = min(getattr(stmt, "lineno", node.lineno), node.lineno)
        span = lines[first - 1:node.end_lineno]
        if any("i18n: ok" in ln for ln in span) or node.lineno in off:
            continue
        # claves de datos / cabeceras FITS / nombres de archivo: sin espacios y en snake_case o MAYÚSCULAS
        if re.fullmatch(r"[a-z0-9_./-]+|[A-Z0-9_ -]+", text) and not re.search(r"[áéíóúñ]", text):
            continue
        bad.append(f"{path.name}:{node.lineno}: {text[:80]!r}")
    return bad


def check_pairs(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def fields(s):
        return sorted({f for _, f, _, _ in string.Formatter().parse(s) if f})

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if fn not in TR_FUNCS:
            continue
        args = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if fn == "tr" and len(args) >= 2:
            pairs = [(args[0], args[1])]
        elif fn == "plural" and len(args) >= 4:
            pairs = [(args[0], args[2]), (args[1], args[3])]
        else:
            if any(isinstance(a, ast.JoinedStr) for a in node.args):
                out.append(f"{path.name}:{node.lineno}: f-string dentro de {fn}() (usa marcadores {{}})")
            continue
        for es, en in pairs:
            try:
                if fields(es) != fields(en):
                    out.append(f"{path.name}:{node.lineno}: marcadores distintos {fields(es)} / {fields(en)}")
            except ValueError as exc:
                out.append(f"{path.name}:{node.lineno}: formato inválido ({exc})")
    return out


def main():
    files = sorted(p for p in (APP / "astro_library").glob("*.py") if p.name not in SKIP_FILES)
    bad, pairs = [], []
    for p in files:
        bad += scan_file(p)
        pairs += check_pairs(p)
    if bad:
        print("Literales en español sin tr():")
        print("\n".join(bad))
    if pairs:
        print("tr()/plural() con problemas:")
        print("\n".join(pairs))
    assert not bad and not pairs, f"{len(bad)} sin traducir, {len(pairs)} pares mal"
    print(f"1 {len(files)} archivos sin textos en español fuera de tr(); pares es/en con los mismos marcadores")

    from astro_library import i18n
    assert i18n.language_for_system("es_ES") == "es" and i18n.language_for_system("es-419") == "es"
    assert i18n.language_for_system("en_GB") == "en" and i18n.language_for_system("fr_FR") == "en"
    assert i18n.language_for_system(None) == "en" and i18n.language_for_system("C") == "en"
    print("2 idioma del sistema: es_* → es, en_* → en, otro → en")

    from astro_library import rejection as rj
    legacy = ["Excentricidad 0.73 > 0.65", "FWHM 5.25″ > 4.83″", "SNR baja (31 vs mediana 270)",
              "Fondo alto (812.40 vs mediana 640.10)", "BG Rate 3.10 > 1.4 × mediana",
              "Estrellas dobles (salto del guiado): 97 % de las estrellas repetidas a 17 px",
              "Detección sospechosa: FWHM 1.10 < 0.6 × mediana (¿nubes / píxeles calientes?)",
              "Trazas en una dirección (guiado): coherencia 0.81 en el centro", "Archivo FITS ilegible",
              "Pocas estrellas (120 vs mediana 480)", "Ruido de fondo alto (12.3 vs mediana 8.1 ADU)",
              "Redondez irregular (desv. 0.210 vs mediana 0.090)", "FWHM 3.10 > mediana 2.40 + 2σ",
              "FWHM 4.10 px > 1.17 × mediana", "Sin estrellas detectadas",
              "Detección sospechosa: FWHM 0.90″ por debajo del límite del equipo"]
    i18n.set_language("es")
    for old in legacy:
        code = rj.migrate_reason(old)
        assert code.startswith(rj.REASON_PREFIX), old
        # el texto en español regenerado es idéntico al antiguo (salvo la nota final de la sospechosa)
        assert rj.reason_text(code) == old, (old, rj.reason_text(code))
        assert rj.reason_metric(old) == rj.reason_metric(code)
    i18n.set_language("en")
    en = [rj.reason_text(rj.migrate_reason(o)) for o in legacy]
    assert all(not SPANISH.search(t.replace("FITS", "")) or "BG Rate" in t for t in en), en
    assert rj.reason_text("texto libre") == "texto libre"
    assert rj.reason_metric("Excentricidad 0.73 > 0.65") == "ecc"
    print("3 motivos: JSON antiguos en español → código; se muestran igual en español y en inglés:")
    for t in en[:4]:
        print("   ", t)
    # 4 aviso de la vista «Rechazadas» (main.rejected_notice_text): completo en los dos idiomas y nombra la acción
    # real del menú contextual (se extrae del código fuente para no importar Qt)
    src = (APP / "astro_library" / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "rejected_notice_text")
    ns = {"tr": i18n.tr}
    exec(compile(ast.Module([fn], []), "main.py", "exec"), ns)
    i18n.set_language("es")
    es_txt = ns["rejected_notice_text"]()
    i18n.set_language("en")
    en_txt = ns["rejected_notice_text"]()
    for key in ("FWHM", "SNR", "sugerencia", "tuya", "clic secundario", "Aceptar manualmente"):
        assert key in es_txt, key
    for key in ("FWHM", "SNR", "suggestion", "yours", "secondary click", "Accept manually"):
        assert key in en_txt, key
    assert es_txt != en_txt
    # la acción nombrada existe en el menú contextual con ese mismo texto
    assert 'tr("Aceptar manualmente", "Accept manually")' in src
    assert "notice_font.setBold(True)" in src and "self.reject_notice.setFont(notice_font)" in src   # en negrita
    assert "self.reject_notice.setVisible(i == 2)" in src      # solo visible en la vista «Rechazadas»
    print("4 aviso de rechazadas completo en es/en y nombra «Aceptar manualmente» / «Accept manually»")
    i18n.set_language("es")
    print("OK")


if __name__ == "__main__":
    main()
