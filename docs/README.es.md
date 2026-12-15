<p align="center">
  <a href="README.md">English</a> | <b>Español</b>
</p>

<p align="center">
  <img src="../app/assets/astro_library.png" alt="Icono de Astro Library" width="128">
</p>

<h1 align="center">Astro Library</h1>

<p align="center">
  Revisa, puntúa y organiza tus tomas FITS de astrofotografía antes de apilar.<br>
  Visor Blink · análisis de calidad en batch · rechazo por niveles · organización por filtro
</p>

<p align="center">
  <a href="../app/LICENSE"><img alt="Licencia: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/licencia-PolyForm%20Noncommercial%201.0.0-orange"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-probado-success">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-probado-success">
</p>

---

**Astro Library** es una aplicación de escritorio para **Windows y macOS**, en Python + Qt (PySide6), para la fase más pesada de una sesión de
astrofotografía: mirar cientos de *lights*, quitar las malas y dejar el resto ordenado para apilar. Funciona con cámaras
**mono** (LRGB, SHO) y **color / OSC**, y está pensada para las carpetas que crean ASIAIR, NINA, StellaVita y similares.

La app mide cada toma (FWHM, excentricidad, SNR, fondo, estrellas…), propone qué tomas rechazar según tu equipo y la
estadística de la propia sesión, te deja revisarlas en un visor tipo **Blink** y, cuando decides, las mueve a
`light/<FILTRO>/` o a `rejected/`. **Nunca borra ni sobrescribe nada**: lo rechazado puede ir a la Papelera del
sistema, que es recuperable.

> La interfaz está en **español e inglés** (Archivo → Configuración → Apariencia). **ORGANIZE FILES**
> se llama igual en los dos idiomas.
> *This README is also available in [English](README.md).*

## Índice

- [Idioma](#idioma)
- [Capturas](#capturas)
- [Características](#características)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Guía de uso](#guía-de-uso)
- [Cómo decide qué rechazar](#cómo-decide-qué-rechazar)
- [El archivo de sesión `fits_organizer_session.json`](#el-archivo-de-sesión-fits_organizer_sessionjson)
- [Archivos que la app ignora](#archivos-que-la-app-ignora)
- [Notas técnicas](#notas-técnicas)
- [Estructura del código](#estructura-del-código)
- [Pruebas](#pruebas)
- [Licencia](#licencia)

## Idioma

La app está en **español** e **inglés**. El idioma se elige en **Archivo → Configuración → Apariencia**
(*Español* / *English*) y cambia al momento, sin reiniciar, con la misma librería. La primera vez la app usa el idioma del
sistema (español si el sistema está en español; inglés en cualquier otro caso) y después recuerda tu elección en
`astro_library_settings.json`.

Los motivos de rechazo se guardan en `fits_organizer_session.json` como **códigos** (p. ej. `@ecc|v=0.73|lim=0.65`) y se
traducen al mostrarlos, así que una carpeta analizada en un idioma se lee bien en el otro. Los JSON antiguos, con los
motivos escritos en español, se convierten al abrirlos. Las notas de referencia de la tabla de filtros
(`app/data/filters.json`) solo están en español.

## Capturas

**Panel de rechazo, vista Simple:** cinco niveles con una vista previa de cuántas tomas rechazaría cada uno.

![Panel de rechazo, vista Simple](screenshots/panel_simple.png)

**Vista Avanzada:** umbrales por filtro editables y la estadística robusta de la sesión.

![Panel de rechazo, vista Avanzada](screenshots/panel_avanzada.png)

**Datos del equipo:** lo que la app dedujo del header del FITS y de sus tablas locales de filtros y cámaras.

![Panel de rechazo, Datos del equipo](screenshots/panel_equipo.png)

<table>
  <tr>
    <td width="55%"><img src="screenshots/tabla_motivo_rechazo.png" alt="Celda del motivo de rechazo resaltada"></td>
    <td><img src="screenshots/seleccion_estado.png" alt="Colores de fila según el estado"></td>
  </tr>
  <tr>
    <td>Las tomas Rechazadas salen en rojo, con la celda de la métrica que causó el rechazo resaltada.</td>
    <td>La fila seleccionada conserva el color de su estado (Aceptada, Rechazada o marca manual ✋).</td>
  </tr>
</table>

*Capturas hechas con FITS sintéticos.*

## Características

- **Pantalla de inicio** que muestra lo que se va cargando y abre la app ya con la librería leída, y **Acerca de**
  (botón ⓘ o menú Ayuda) con la versión, la licencia y el enlace para [comentar en GitHub](https://github.com/rvacoder/AstroLibrary/issues).
- **Archivos dañados**: un FITS con el encabezado roto o a medio copiar no detiene la lectura; se avisa bajo el árbol
  con su nombre y la app no lo mueve ni lo borra. Si la lectura tarda, «Abrir sin esperar» abre la app mientras sigue.
- **Biblioteca** como pantalla principal: tu librería ordenada por cámara, año, sesión y objeto, con tomas,
  integración, noches y calibración; desde ella se importa y se organiza.
- **Visor Blink** con Play/Pause, velocidad de 0.1 a 2 s, zoom y estiramiento automático estilo PixInsight (STF).
  Debayer *superpixel* para OSC.
- **Comparar con la mejor**: cortina entre la toma elegida y la mejor de su filtro, alineadas por sus estrellas.
- **Análisis batch en paralelo** con [`sep`](https://github.com/kbarbary/sep): FWHM, excentricidad, desviación de
  redondez, SNR, número de estrellas, fondo, ruido del fondo, BG Rate y **estrellas dobles** por salto del guiado.
- **Panel de rechazo** con 5 niveles (de *Muy permisivo* a *Muy estricto*), vista Avanzada con umbrales por filtro y
  límites calculados a partir de tu equipo (escala ″/px, filtro, cámara, seeing y guiado).
- **Detección de coma, curvatura e inclinación**: con objetivos sin corrector, mide en el centro de la imagen para no
  rechazar tomas buenas por culpa de las esquinas.
- **Marcas manuales ✋**: acepta o rechaza a mano cualquier toma; la marca se respeta al reanalizar, cambiar de nivel u
  organizar.
- **La pantalla principal recuerda** el tamaño y la posición de la ventana, si la usas maximizada o como ventana y
  el ancho que des a los paneles.
- **Resumen del objeto** bajo el listado: horas aceptadas y rechazadas, desglose por filtro, noches, equipo, calidad,
  apilados y peso en disco; con **Copiar** y **Exportar a TXT**.
- **Importar** las tomas de la noche desde el USB del ASIAIR / Stellavita (automático, se abre al conectarlo) o cualquier
  carpeta (manual) a una librería: cada toma va a su cámara, sesión, objeto y filtro; darks y bias a la calibración maestra del mes; copiar o
  mover con seguridad y resumen antes de hacer nada.
- **Organización por filtro**: al analizar, las tomas van solas a `light/<FILTRO>/` o `rejected/`, con nombres de filtro unificados
  (Blue/B → **B**, Hydrogen-alpha/Ha → **Ha**, Sulphur II/S → **SII**…).
- **Ignora** apilados, masters de calibración, intermedios procesados y archivos que no son FITS, para no moverlos
  por error. Las vistas previas JPG de ASIAIR se apartan a `previews/`.
- **Portátil**: todo lo que la app sabe de un objeto va en un JSON dentro de su propia carpeta. Puedes mover la
  carpeta de la app o la de los datos a otro PC.
- **Sin internet**: las tablas de filtros (53) y cámaras (67) viajan con la app en `data/`.

## Requisitos

- **Python 3.10 a 3.13** (recomendado 3.12). `sep` todavía no publica paquetes para Python 3.14.
  - Windows: <https://www.python.org/downloads/windows/> o `winget install Python.Python.3.12`.
  - macOS: <https://www.python.org/downloads/macos/> (instalador *universal2*, vale para Intel y Apple Silicon) o
    `brew install python@3.12`.
- **Windows 10/11** (probado) o **macOS 11 Big Sur o posterior, Intel o Apple Silicon** (M1, M2…). Todas las
  dependencias tienen paquetes precompilados para ambos Mac; en macOS 11–13 pip elige sola una versión de PySide6
  compatible (las más nuevas piden macOS 14).

> **macOS: probado en un Mac real** con el lanzador `run.command`, que requiere Python 3.10–3.13 instalado.
> Cualquier aviso de error es bienvenido.
- Dependencias (las instala `run.bat` o `pip`), en [`app/requirements.txt`](../app/requirements.txt): PySide6, pyqtgraph, numpy,
  astropy, sep y Send2Trash (más pywin32 en Windows).

## Instalación

En la raíz de la descarga solo hay cuatro archivos; todo lo demás está dentro de `app/` y `docs/`:

| Archivo | Qué hace |
|---|---|
| `run.bat` | Abre la app en Windows |
| `run.command` | Abre la app en macOS |
| `create_desktop_shortcut.bat` | Pone el icono «Astro Library» en el Escritorio de Windows |
| `create_desktop_shortcut.command` | Pone «Astro Library.app» en el Escritorio del Mac |

No hay ningún `.exe` que descargar: la app se ejecuta desde su código con el Python instalado en tu equipo.

### Windows: `run.bat`

1. En la página de GitHub pulsa **Code → Download ZIP** y **extrae el ZIP entero** (clic derecho → *Extraer todo…*)
   donde quieras. No ejecutes los archivos desde dentro del ZIP. También puedes clonarlo:
   ```bash
   git clone <url-del-repositorio> AstroLibrary
   ```
2. Instala Python 3.10+ si no lo tienes (ver [Requisitos](#requisitos)).
3. Haz **doble clic en `run.bat`**. Si Windows avisa de que el archivo viene de internet, elige **Más información →
   Ejecutar de todos modos** (es un archivo de texto: puedes abrirlo en el Bloc de notas y leer lo que hace).
   - **La primera vez** busca Python (prefiere 3.12, 3.13, 3.11 y 3.10 a través de `py`, y si no, `python`), crea el
     entorno `app\.venv\` e instala ahí las dependencias, con la caché de pip en `app\.cache\pip\`. Tarda unos
     minutos y muestra el progreso en una consola.
   - **Las siguientes veces** comprueba que el entorno funciona y abre la app directamente, sin consola.
   - Si cambian las dependencias, instala solo lo necesario. Si `.venv` está roto (por ejemplo, copiaste la carpeta
     a otro PC), lo borra y lo vuelve a crear.
4. Opcional: haz **doble clic en `create_desktop_shortcut.bat`** para crear «Astro Library» en el Escritorio, con su
   icono. Desde ahí puedes anclarlo a Inicio o a la barra de tareas. Si mueves la carpeta de la app, vuelve a
   ejecutarlo.

Variantes de `run.bat`:

```bat
run.bat                      :: abre la app
run.bat "D:\Sesiones\M42"    :: abre la app con esa carpeta
run.bat --console            :: abre con consola para ver errores (si la app no aparece)
run.bat --reinstall          :: borra .venv y reinstala todo
```

`run.bat` usa rutas relativas a sí mismo, así que puedes mover o copiar la carpeta. Para llevarla a otro PC, cópiala
sin `app\.venv` ni `app\.cache` (pesan cientos de MB) y se reinstalará sola la primera vez.

**Tus datos** (preferencias `astro_library_settings.json`, filtros propios `app/data/user_filters.json`, respaldos del
catálogo) se guardan dentro de `app/`. Para actualizar, extrae la versión nueva sobre la carpeta anterior. Si vienes de
una versión que los guardaba en la raíz, se copian a `app/` la primera vez que arranca y los antiguos no se borran;
vuelve a ejecutar el script del acceso directo, porque el icono cambió de sitio. También se copian los ajustes guardados
cuando la app se llamaba Fits Organizer (`fits_organizer_settings.json`).

### macOS: `run.command`

1. Descarga el repositorio (**Code → Download ZIP**) y descomprímelo donde quieras (por ejemplo, en Documentos), o
   clónalo con `git clone <url-del-repositorio> AstroLibrary`.
2. Instala Python 3.10–3.13 si no lo tienes (ver [Requisitos](#requisitos)). `run.command` busca `python3.12`,
   `python3.13`, `python3.11` y `python3.10` en el PATH, en `/Library/Frameworks/Python.framework` (python.org) y en
   Homebrew (`/opt/homebrew`, `/usr/local`). No usa el `python3` de Apple (es 3.9).
3. Haz **doble clic en `run.command`**. Se abre la Terminal:
   - **La primera vez** crea el entorno `app/.venv/` e instala ahí las dependencias, con la caché de pip en
     `app/.cache/pip/`. Tarda unos minutos.
   - **Las siguientes veces** abre la app directamente y puedes cerrar la ventana de la Terminal (la app sigue
     abierta). Igual que `run.bat`, reinstala solo si cambian las dependencias, falta un paquete o `.venv` está roto.
   - Quita la marca de cuarentena de internet (`com.apple.quarantine`) de la carpeta de la app, para que macOS no
     vuelva a preguntar por los demás archivos.
4. Opcional: haz **doble clic en `create_desktop_shortcut.command`** para crear **«Astro Library.app»** en el
   Escritorio, con su icono. Ábrela sin Terminal y arrástrala al Dock o a Aplicaciones si quieres. Si falta instalar
   dependencias, abre `run.command` en la Terminal para que veas el progreso. Si mueves la carpeta de la app, vuelve a
   ejecutarlo.

**La primera vez que lo abras, macOS puede bloquearlo** porque viene de internet y no está firmado:

- Haz **clic derecho (o Control‑clic) sobre `run.command` → Abrir → Abrir**. Solo hace falta una vez.
- En macOS 15 Sequoia o posterior ese atajo ya no aparece: intenta abrirlo, cierra el aviso y ve a
  **Ajustes del Sistema → Privacidad y seguridad → «Abrir igualmente»**.
- Si dice que **no tienes permiso** o no hace nada, el archivo perdió el permiso de ejecución al descomprimir.
  Abre la Terminal en la carpeta y ejecuta:
  ```bash
  chmod +x run.command create_desktop_shortcut.command
  ```
  (o, sin cambiar permisos, `bash run.command`).

Variantes de `run.command` (desde la Terminal, en la carpeta de la app):

```bash
./run.command                       # abre la app
./run.command "/Volumes/Data/M42"   # abre la app con esa carpeta
./run.command --console             # deja la app en primer plano para ver errores
./run.command --reinstall           # borra .venv y reinstala todo
```

El registro de la app abierta sin `--console` queda en `app/.cache/astro_library.log`. En el Mac, `Ctrl` de los atajos
es `⌘`, y **Salir** está en el menú de la app (`⌘Q`).

### Manual (Windows, macOS o Linux)

```bash
cd app
python -m venv .venv            # en macOS: python3.12 -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS:    source .venv/bin/activate
pip install -r requirements.txt
python -m astro_library       # o: python -m astro_library "/ruta/a/la/sesion"
```

## Guía de uso

La app abre en la **Biblioteca**, la pantalla principal. Trabaja con una **librería**: una carpeta que la app ordena así:

```
MiLibreria/
├── _catalog/
│   ├── library.db                          ← catálogo (SQLite)
│   └── backups/                            ← copias automáticas del catálogo
└── ASI2600MC/                              ← una carpeta por cámara
    ├── 00_MASTER_CALIBRATION/
    │   └── 2026-12/
    │       ├── Bias/
    │       └── Darks/
    └── 2026/
        └── Session_1202_Tubo/              ← mes y día de la primera noche + el nombre que elijas
            ├── Flats/
            ├── DarkFlats/                  ← opcional
            └── NGC5139/
                ├── fits_organizer_session.json   ← lo que la app sabe de este objeto
                ├── light/<FILTRO>/               ← tomas aceptadas por filtro
                ├── all/                          ← solo mientras está preparado para apilar
                ├── rejected/
                ├── stacked/                      ← tus masters (.fits / .xisf)
                └── processed/                    ← tus TIFF / JPG / PNG
```

- La **cámara** sale de `INSTRUME` (y `BAYERPAT` para distinguir color de mono).
- Una **sesión** es un grupo de flats: la misma cámara y telescopio / lente, aunque abarque varias noches. Si haces
  flats nuevos, abre otra sesión. Su nombre es `Session_` + mes y día de la primera noche (`MMDD`) + lo que tú escribas
  (por defecto, el telescopio abreviado:
  `William Optics – RedCat 51` → `WORedCat51`; sin espacios ni acentos). El año es el de su carpeta (el de la primera noche, aunque la
  sesión siga en enero), así que el mismo nombre puede repetirse en años distintos. Las sesiones de versiones
  anteriores, con el año en el nombre, siguen valiendo: al abrir la librería la app ofrece quitárselo, con la lista
  delante y tras confirmarlo (también en **Configuración → Mantenimiento**); si dos quedaran igual, la segunda lleva
  `-2`. Si montas un reductor, créalo como otro telescopio / lente (por ejemplo `Askar – 103APO 0.8x`).
- La **noche** es la fecha de (hora local − 12 h).
- `library.db` guarda el índice de la librería y tus equipos. El índice se rehace reescaneando; los nombres de los
  equipos no, por eso se respalda (ver abajo). El estado de cada toma vive en el `fits_organizer_session.json` de su
  objeto. Si venías de una versión anterior, el `library.db` de la raíz se mueve solo a `_catalog/`.
- **Todo lo que la app escribe en el disco tiene nombre en inglés**, sea cual sea el idioma de la interfaz. Al abrir
  una librería de una versión anterior renombra las carpetas en español (`_catalogo` → `_catalog`, `_Importaciones` →
  `_imports`, `_Calibracion` → `_Calibration`, `00_CALIBRACION_MAESTRA` → `00_MASTER_CALIBRATION`) sin sobrescribir
  ni borrar ningún archivo.
- **Después de importar** solo se leen los objetos y sesiones que han recibido archivos, y el árbol sigue a la vista
  mientras tanto. **Actualizar** (F5) revisa en segundo plano qué cambió en el disco y lee solo lo nuevo o modificado; **Verificar biblioteca** (Ctrl+Mayús+F5) relee todas las tomas, también sin vaciar el árbol.
- **Respaldos del catálogo**: tras importar, organizar o borrar, y al cerrar la app, si el catálogo cambió y pasó al
  menos una hora desde la última copia. Se guardan en `_catalog/backups/` y en `app/backups/<nombre de la librería>/`, en
  la carpeta de la app: las 10 más recientes y, además, la última de cada uno de los últimos 7 días. Si el disco de la librería no
  está conectado, no se hace nada.
- **Recuperación**: si `library.db` falta o no abre, la app avisa y restaura la copia más reciente que sí abra; si no
  hay ninguna, lo reconstruye reescaneando. **Archivo → Restaurar desde respaldo…** permite elegir una copia a mano.
- Las carpetas organizadas con versiones anteriores (`<objeto>/organized/`, `_Calibration/`) se siguen viendo; sus tomas
  no se reorganizan solas.

### La Biblioteca

![Biblioteca](screenshots/library.png)

- **Archivo → Seleccionar librería…** (o Configuración → Librería) elige la carpeta raíz de la librería. La app la recuerda y al arrancar abre esa.
- La ventana tiene tres paneles:
  - **Árbol de carpetas** (izquierda): cámara → año → sesión → objeto → filtro (si el objeto tiene un solo filtro, su
    carpeta no se muestra: sus archivos se ven al elegir el objeto). También se ven las carpetas que crees
    tú; las que estén dentro de un filtro cuentan como tomas de ese filtro. Cada sesión tiene su carpeta **Flats** si
    hay archivos; va antes que los objetos, igual que una carpeta de procesados (`processed` / `Procesados`) guardada en
    la sesión. **Flats** (azul claro), **stacked** (azul violáceo), **processed** (morado claro) y **rejected** (rojo) tienen color
    propio; las tres últimas van en negrita y cursiva, y los archivos de processed usan su color.
    Dentro de un objeto el orden es processed, stacked, los filtros (alfabéticamente, con las demás carpetas) y
    rejected al final.
    Encima del árbol están **Expandir todo** y **Contraer todo**, y una caja para **buscar objetos** (`Ctrl+F` / `⌘F`):
    deja en el árbol los objetos cuyo nombre contiene lo escrito, sin distinguir mayúsculas ni espacios (`M41` = `M 41`).
  - **Archivos** (centro): lo que hay en la carpeta elegida y sus subcarpetas, con filtro, duración, tamaño,
    resolución y fecha (el estado sale en el tooltip). Se llena al elegir un **objeto o algo dentro de él** (también
    `Flats` o una carpeta final de calibración); en una cámara, un año o una sesión queda vacío, para no cargar miles de
    archivos. Encima sale cuántos se están viendo. El nombre de una toma rechazada se ve en rojo. Los archivos salen en un
    orden fijo: processed, stacked, lights y rejected, por nombre dentro de cada grupo. El encabezado **Archivo** no
    ordena; los demás ordenan dentro de cada grupo.
  - **Resumen del objeto** (centro, abajo): totales del objeto entero, con **Copiar** y **Exportar a TXT**.
  - Al hacer clic en una carpeta con archivos queda elegido el primero del listado, así se ve al momento.
  - **Vista previa** (derecha, plegable con **Vista previa**): el FITS elegido (con auto stretch), JPG o PNG. Se lleva el
    ancho que sobra.
- **Flats, darks, bias y darkflats** se ven y se previsualizan, pero no se organizan ni se analizan.
- **FITS dañados**: si algún archivo no se puede leer, bajo el árbol sale un aviso. Al hacer clic, la app va a él y lo
  deja elegido en el listado (con varios, cada clic pasa al siguiente). Sale con icono de aviso, «Dañado» y el motivo al
  pasar el ratón; la vista previa lo explica y se puede enviar a la Papelera con `Supr` o clic derecho.
- **Borrar como en un explorador**: `Supr` (`⌫` o `⌘⌫` en macOS) o clic derecho envían los archivos o carpetas elegidos a
  la **Papelera del sistema**, nunca de forma permanente y siempre con confirmación. Si la unidad no tiene Papelera (red,
  unidad extraíble, Papelera desactivada o demasiado pequeña), no se borra nada. El JSON de sesión del objeto se
  actualiza; un archivo que recuperes de la Papelera vuelve como sin analizar.
- **Clic derecho → Abrir ubicación**: una carpeta se abre mostrando su contenido; un archivo se muestra seleccionado en el
  Explorador / Finder (en Linux se abre su carpeta).
- **Clic derecho sobre tomas → Aceptar manualmente / Rechazar manualmente / Quitar marca manual** (volver al criterio
  automático), **Copiar nombre** y **Copiar ruta completa**, como en el Analizador. La toma se mueve al momento, como en el Analizador: rechazada a
  `rejected/`, aceptada a `light/<FILTRO>/` (no se sobrescribe nada: un nombre repetido recibe un número). La marca se
  guarda en el JSON de sesión del objeto.
- Con el Analizador abierto, la Biblioteca actualiza el objeto que se analiza (por ejemplo, aparece `rejected/`).
- **Archivo → Configuración** (`Ctrl+,` / `⌘,`, o el botón ⚙ arriba a la derecha): librería, respaldos del catálogo, importación por defecto y márgenes
  de los avisos, equipo (telescopios y reductores), nivel de rechazo por defecto, apariencia (idioma y temas de color:
  azul, bosque u océano, con tus propios colores para la interfaz y las carpetas; *rejected* va siempre en rojo),
  borrado y mantenimiento (reescanear, limpiar la caché de lectura, abrir el registro de errores).
- **Arrastrar y soltar desde el Explorador / Finder** sobre una sesión (o cualquier carpeta dentro de ella) importa los
  archivos o carpetas a esa sesión. Siempre aparece una confirmación: eliges **copiar o mover** (empieza con tu opción por
  defecto) y ves la sesión de destino, el objeto detectado en cada archivo (cada toma va a ese objeto, no a la carpeta
  donde la sueltes), cámara, filtro, noches y avisos. Una cámara distinta no se puede confirmar.
- **Soltar en cualquier otro punto del panel del árbol** (una cámara, un año, el espacio vacío, el buscador o los
  botones) abre Importar y lee lo soltado, igual que la zona de arrastre de su modo Manual: los objetos se detectan en
  los archivos y la sesión se elige o se crea en el último paso. Sobre un objeto que está en `all/` no se puede soltar.
- **Clic derecho → Importar a esta sesión…**: sobre una sesión o cualquier carpeta dentro de ella (objeto, filtro,
  Flats…). Es el mismo Importar, pero todo va a esa sesión, sin preguntar telescopio / lente ni sesión (los darks y bias siguen
  yendo a la calibración de la cámara). Las tomas de otra cámara se bloquean; otra focal o noches lejanas solo avisan.
- **Alias de objeto** (clic derecho sobre un objeto → **Cambiar nombre (alias)…**, o `F2`): renombra su carpeta, en
  todas las sesiones donde esté, con confirmación (`IC1805` → `Corazon`). El alias se recuerda: las próximas tomas de ese
  objeto van a la carpeta con el alias, y se puede buscar por el alias o por el ID. Para volver al original, escribe el ID.
  El mismo nombre puede
  repetirse en sesiones distintas; solo no se renombra si no vale o si ya existe esa carpeta dentro de la sesión.
  En Windows también funciona con el Explorador mirando dentro de la carpeta; si un programa tiene abierto alguno de
  sus archivos, la app dice cuál es.
- **Nombre del objeto** (Configuración → Librería, activado por defecto): un objeto de catálogo lleva su nombre en la
  carpeta, en el idioma elegido: `M33 [Galaxia del Triángulo]` / `M33 [Triangulum Galaxy]`. Las carpetas nuevas lo
  reciben al importar; al **Actualizar** (`F5`) o **Verificar biblioteca** la app lista las que aún se llaman solo `M33`
  (o con el nombre en el otro idioma) y las renombra tras una confirmación. Los nombres que escribas tú no se tocan.
  El catálogo (344 objetos: Messier y Caldwell completos, más NGC, IC, Sharpless, Barnard… populares) viene de
  Astro Gallery y va dentro de la app.
- En las carpetas **processed**, la cifra del árbol es el número de archivos que contienen.
- **🔍 Analizar Lights** abre el **Analizador** de **un** objeto (el doble clic en el árbol solo despliega o pliega la
  carpeta; también en el clic derecho sobre el objeto): visor Blink y análisis. Se abre al 80 % de la ventana principal, que queda bloqueada hasta cerrarlo. `F5` revisa si hay cambios en la librería.
- **Organizar actúa sobre la carpeta elegida hacia abajo**: una cámara o una sesión abarca todos sus objetos
  (`Ctrl`/`⌘` o `Mayús` + clic para elegir varias).
- Leer la librería no mueve ninguna toma (solo actualiza `library.db`).

### 0. Importar tomas nuevas
**📥 Importar** (Ctrl+I) trae las tomas desde el USB del ASIAIR / Stellavita, o desde cualquier carpeta, a la librería
elegida.

- Al elegir los archivos no se pregunta nada de sesiones: objeto, cámara, filtro y noche salen de cada archivo.
- La pantalla recuerda las reglas para importar bien: por tandas (una noche o sesión cada vez), sin mezclar cámaras y
  revisando el resumen.

- **Automático**: la app lista solo las **unidades externas** (USB, tarjeta SD, FireWire; en macOS también lo que el
  sistema declare como no interno). Los discos internos, las unidades de red y las imágenes de disco no se recorren.
  Reconoce por contenido un **ASIAIR** o un **Stellavita**; cualquier otra unidad externa con FITS también aparece.
  El tipo sale de `IMAGETYP` (o del nombre) y el objeto de la carpeta, la secuencia o el nombre del archivo; `IC342`,
  `IC_342` e `IC 342` son el mismo. Las lights sin objeto se importan si escribes el nombre (doble clic en la fila).
- **Al conectar una memoria USB** (o tarjeta, o disco externo) con tomas FITS, la app abierta lo detecta y abre
  Importar con esa unidad elegida; no importa nada por sí sola. No cuentan las unidades que ya estaban conectadas al
  abrirla ni la de la librería, y si está ocupada espera a quedar libre. Se apaga en **Configuración → Importar**.
- **Manual**: arrastra carpetas, FITS o imágenes a la zona grande, o haz clic para elegir una carpeta (se abre en la última que
  elegiste).
- **Mientras se leen los archivos** los dos modos quedan deshabilitados y el avance se ve en negritas; para cambiar de
  origen, pulsa **Cancelar**.
- **N.I.N.A.**: se leen sus encabezados (el objeto sale de `OBJECT`), sus plantillas de carpetas
  (`<objeto>/<fecha>/LIGHT/<filtro>/`) y, cuando el encabezado no lo dice, el tipo, filtro, exposición, ganancia y
  temperatura del nombre del archivo.
- Las tomas son FITS (`.fits`, `.fit`, `.fts`). Los `.xisf` de PixInsight no se admiten: se avisa y se dejan donde están.
- **Columna Cámara** en la lista de lo que se va a importar. Si lo marcado trae más de una cámara (cada una va a su
  propia sesión), las celdas se resaltan y un aviso lo explica; al dejar el cursor encima se ven `INSTRUME` y
  `BAYERPAT` del encabezado, de donde sale la cámara.
- **Apilados y procesadas** (modo Manual): los FITS apilados van a `<objeto>/stacked/`; los FITS calibrados o
  registrados y las imágenes (`.png`, `.tif`, `.tiff`, `.jpg`, `.jpeg`) a `<objeto>/processed/`. No se analizan ni
  cuentan como tomas. Van a la sesión de las lights de su objeto (la de esta importación o la más reciente que lo tenga);
  si ninguna lo tiene, no se importan y se avisa. Las vistas previas de una toma (el JPG pequeño del ASIAIR) no se importan, y en modo Automático no se leen
  imágenes.
- **Último paso — la sesión**, una por cámara. Arriba, una línea con lo que se va a importar (**Ver detalle** muestra la
  tabla por objeto y las carpetas de destino). Debajo, para cada cámara:
  - las **3 sesiones más recientes** de esa cámara y ese año, como `CÁMARA - AÑO - Session_…`, y **Ver todas** para
    el resto. Si lo importado empieza en enero, también se ofrece la que empezó en diciembre;
  - **Crear nueva sesión**: solo aquí se elige el telescopio / lente (propuesto por `FOCALLEN`; si no está, se crea:
    un solo campo busca en el catálogo como **Marca – Modelo** o admite otro nombre) y, si quieres, el final del
    nombre `Session_MMDD_…` (por defecto, el telescopio abreviado; se comprueba que no exista ya en esa cámara y año).
  Si hay sesiones de ese año no viene nada marcado y no se importa hasta elegir; si no hay ninguna, se abre
  directamente **Crear nueva sesión**. Los avisos (focales, noches, flats que faltan, MOVER) salen debajo.
- **Destino**: lights en `<sesión>/<Objeto>/light/<FILTRO>/`; flats y dark flats en la sesión; darks y bias en `00_MASTER_CALIBRATION/<AAAA-MM>/`.
- **COPIAR ARCHIVOS / MOVER ARCHIVOS**, con *Recordar mi elección* (se guarda al marcarlo, aunque canceles). Dentro del mismo disco, MOVER es instantáneo (no copia nada); desde otro disco copia, verifica y solo entonces borra del
  origen. Nunca se sobrescribe: una toma que ya está en la librería se salta; si coincide el nombre pero el contenido es
  otro, recibe el sufijo `_1`.
  Al MOVER, antes de borrar del origen una toma que ya estaba en la librería se comparan las dos byte a byte: con
  muchas repetidas tarda unos minutos (el resumen lo avisa, se ve el avance y se puede cancelar).
- **Continuar** muestra una pantalla de análisis con su avance (lectura de la librería, comparación de archivos); se puede cancelar.
- Siempre se muestra un **resumen** antes de hacer nada y se bloquea si no hay espacio. Se puede cancelar sin dejar
  archivos a medias.
- Importar no analiza ni pregunta qué analizar: se hace después, un objeto cada vez, con **Analizar Lights**.
- Al terminar pregunta si quieres **ver lo importado**: con **Sí** se eligen en el árbol los objetos de la sesión que
  recibieron archivos y se listan sus tomas (si fueron varias sesiones, la más reciente).

![Importar: qué importar](screenshots/en/import_select.png)
![Importar: resumen](screenshots/en/import_summary.png)

### 1. Analizar Lights
Selecciona un objeto y pulsa **🔍 Analizar Lights** para abrir el Analizador. Se lee el header de cada toma: `FILTER`, `BAYERPAT`, `EXPTIME`,
`CCD-TEMP`/`SET-TEMP` y, del equipo, `INSTRUME`, `FOCALLEN`, `XPIXSZ`, `XBINNING`, `GAIN`, `EGAIN`, `PIERSIDE` y
`APTDIA`. Una toma sin `FILTER` (o con `None` / `No Filter`) se trata como **OSC**. **← Biblioteca** vuelve a la
pantalla principal. También puedes arrancar la app con la carpeta de un objeto como argumento para ir directo.

### 2. Ejecutar Análisis Batch
Mide cada toma en paralelo y la etiqueta como **Aceptada** o **Rechazada** según el nivel del panel de rechazo
(`🎚 Rechazo: …` en la barra superior, o `Ctrl+R` / `⌘R`). Pasa el ratón sobre una fila para ver los motivos del rechazo.

- Si reabres una carpeta ya analizada, las métricas se recuperan del JSON de sesión sin volver a medir. Solo se miden
  las tomas nuevas o modificadas, y la barra de estado lo avisa (*3 tomas nuevas, 1 modificada y 2 borradas*).
- Cuando todas las tomas están medidas, el botón pasa a **↻ Reanalizar**, que mide todo de nuevo (pide confirmación;
  las marcas manuales se conservan).
- Cambiar el nivel o los umbrales **no** obliga a reanalizar.

Debajo de la lista, el **Resumen del análisis por filtro** muestra por filtro el total, las aceptadas, las rechazadas,
el % de rechazo y las marcas manuales. Clic en una fila para ver solo ese filtro; clic en TOTAL para verlos todos. Los
botones **Todas · Aceptadas · Rechazadas** filtran la lista por estado.

### 3. Revisar con Blink

| Tecla | Acción |
|---|---|
| `Espacio` / `X` | Alternar Aceptada / Rechazada (queda como marca manual ✋) |
| `←` / `→` | Toma anterior / siguiente |
| `P` | Play / Pause |
| `F` | Reset View (encajar la imagen) |
| `Supr` (Windows) · `⌫` o `⌘⌫` (macOS) | Enviar la toma seleccionada a la Papelera (pide confirmación; Enter acepta) |
| `Ctrl+R` (`⌘R` en macOS) | Panel de rechazo |
| `Ctrl+Shift+A` / `Ctrl+Shift+R` (`⌘⇧A` / `⌘⇧R`) | Aceptar / Rechazar manualmente |
| `Ctrl+Shift+Z` (`⌘⇧Z`) | Quitar la marca manual |
| `F5` | Revisar cambios de la librería (rápido) |
| `Ctrl+Mayús+F5` | Verificar biblioteca: releer todas las tomas |
| `Ctrl+W` (`⌘W`) | Volver a la Biblioteca |

El clic derecho en la lista ofrece además «Mostrar en el Explorador/Finder», «Copiar nombre» y «Copiar ruta completa».

**Comparar con la mejor** (botón sobre la lista, o clic derecho) pone la toma elegida junto a **la mejor de su filtro**:
la aceptada con mayor puntuación. La puntuación compara cada métrica con la mediana de las aceptadas del filtro (FWHM
35 %, SNR 25 %, excentricidad 20 %, estrellas 10 %, fondo 10 %); 100 es una toma típica y no cambia ningún estado.

- Es una **cortina**: la mejor a la izquierda, la elegida a la derecha. El zoom y el desplazamiento son comunes.
- Las dos se **alinean por sus estrellas** (giro, escala, desplazamiento y volteo; hacen falta 12 coincidentes). Si no se
  puede, se muestran sin alinear y con un aviso.
- Mientras se leen y alinean se ve **Alineando…**; puedes cerrar la ventana sin esperar.
- **Cada imagen tiene sus propios botones** para girar 90° / 180° y voltear. Si al girar una dejan de estar alineadas,
  **Realinear** las vuelve a superponer y **Restablecer** quita todos los giros. Es solo para verlas: los archivos no se
  modifican.

### 4. Organizar

**Al analizar un objeto, sus tomas se colocan solas**: aceptadas en `light/<FILTRO>/` y rechazadas en `rejected/`. Si
cambias marcas o el nivel, se recolocan al cerrar el Analizador.

Desde la Biblioteca, sobre la carpeta elegida hacia abajo y con un resumen previo:

| Botón | Qué hace |
|---|---|
| **ORGANIZE FILES** (en Archivo → Configuración → Mantenimiento) | Ordena sin necesidad de analizar: `light/<FILTRO>/` (y `rejected/` si hay análisis o marcas ✋) |
| **PREPARAR PARA APILAR** | Mueve las aceptadas de `light/<FILTRO>/` a `all/`, todas juntas, para apilarlas. Solo para un objeto o una de sus carpetas |
| **RESTAURAR DESDE ALL** | Devuelve las tomas de `all/` a donde estaban. En un objeto preparado, también con clic derecho (pide confirmación). Mientras está en `all/`, ese menú solo ofrece «Abrir ubicación» y «Restaurar desde ALL», y no se puede borrar, renombrar ni soltar archivos sobre el objeto |

Para qué sirve `all/`: *Astro Pixel Processor*, *DeepSkyStacker* y *Siril* no buscan en subcarpetas al importar desde
su interfaz; con los Lights en una sola carpeta se importan y apilan sin ir filtro por filtro. *PixInsight*
(WeightedBatchPreprocessing) sí escanea subcarpetas y no lo necesita. La confirmación lo explica.

**Reescanear y organizar** (clic derecho sobre un objeto o cualquiera de sus carpetas) es para cuando has movido
archivos a mano y la app ya no los cuenta bien. Relee **todo el objeto**, también `stacked/` y `processed/`, enseña
cuántos archivos están fuera de lugar y, si confirmas, los devuelve: tomas a `light/<FILTRO>/` o `rejected/` según su
estado, apilados a `stacked/`, y flats, darks y bias sueltos a la carpeta de calibración de la sesión o de la cámara.
Nunca sobrescribe ni borra. Una toma cuyo `OBJECT` es de otro objeto no se mueve: te avisa y puedes abrir su carpeta.

Las tomas de una carpeta creada por ti (por ejemplo `light/Ha/mejores/`) se quedan ahí al organizar.

**Enviar rechazadas a la Papelera** está en el Analizador: elige la vista **Rechazadas** y pulsa
**🗑 Enviar Rechazadas a la Papelera** debajo del listado. Actúa solo sobre el objeto abierto, pide confirmación y los
archivos se pueden recuperar desde la papelera del sistema.

- `all/` es temporal: al entrar a revisar un objeto las tomas vuelven a su filtro, y al abrir la app se ofrece
  devolverlas. El movimiento se anota en el objeto, así que un cierre a medias se puede deshacer.
- Se llevan a `previews/` las vistas JPG/PNG de las tomas. Un FITS ilegible cuenta como rechazado.
- Los darks, flats o bias sueltos dentro de un objeto no se mueven (ni se analizan). Nunca se sobrescribe: si el nombre existe, se añade
  `_1`, `_2`…

**Rondas de rechazo.** Los rechazos son relativos al conjunto: los límites salen de la estadística de cada filtro, así
que al quitar las peores tomas el umbral se aprieta y un nuevo análisis puede rechazar algunas más. Al borrar tomas
rechazadas la app lo avisa y ofrece **Analizar de nuevo**. Con **Más tarde**, el objeto queda con la marca
**Re-análisis recomendado** (en el árbol de la Biblioteca, en su resumen y en el Analizador) hasta que lo vuelvas a
analizar; entonces se muestra el resultado de la ronda, p. ej. *Ronda 2: 4 rechazadas, antes 18*. Repite hasta que los
rechazos sean muy pocos.

### Aceptar o rechazar a mano (✋)
`Espacio`/`X`, la casilla, el clic derecho o *Edición → Aceptar / Rechazar manualmente* fijan el estado de una toma
con la marca **✋ Manual**. Esa marca se mantiene al reanalizar, cambiar el nivel, organizar y reabrir, y sirve, por
ejemplo, para rescatar una toma de `rejected/`. *Edición → Restablecer todas las marcas manuales…* las quita todas.

### Coma de campo y objetivos sin corrector
Con objetivos fotográficos o telescopios sin corrector, las estrellas de las esquinas salen alargadas en todas las
tomas. La app mide también el centro y las zonas del campo, distingue coma, inclinación del sensor y trazas de guiado,
y, si hay coma, evalúa FWHM, excentricidad y SNR solo en el **50 % central** (40 % o 60 % en *Edición → Corrector /
región central…*). La primera vez que lo detecta en un equipo pregunta si llevas corrector o reductor y recuerda la
respuesta.

### Perfil del filtro (opcional)
La casilla **Usar perfil del filtro** (desactivada por defecto) hace que los límites usen la longitud de onda, el
ancho de banda y el tipo de cada filtro. Si un nombre de `FILTER` no se reconoce, un diálogo sugiere el filtro
probable y permite confirmarlo, elegir otro, crear uno nuevo (se guarda en `app/data/user_filters.json`) u omitirlo.

## Cómo decide qué rechazar

Los límites salen de dos capas, por filtro:

1. **Equipo**: excentricidad máxima y FWHM máximo en segundos de arco, calculados con la escala ″/px, el seeing típico
   a la longitud de onda del filtro, el guiado y la difracción.
2. **Sesión**: mediana ± k·σ robusta de cada métrica en ese filtro (con 4 tomas o más), para detectar nubes, Luna,
   crepúsculo, pérdida de foco o guiado malo respecto a las demás tomas de la noche.

El nivel elegido (Muy permisivo, Permisivo, Normal, Estricto, Muy estricto) ajusta esos factores. Nada cambia hasta
pulsar **Aplicar** en el panel, y el nivel se guarda en el JSON de sesión de cada carpeta.

**Regla de estrellas dobles.** Si un salto del guiado deja **cada estrella repetida** con el mismo desplazamiento en
toda la toma, esta se rechaza **en cualquier nivel**: «estrellas dobles en toda la toma nunca son aceptables». La app
busca, entre las 300 estrellas más brillantes, una copia de cada una al mismo vector; si al menos el **25 %** la tiene,
la toma se rechaza con el motivo *Estrellas dobles (salto del guiado): 97 % de las estrellas repetidas a 17 px*, y la
celda **Dobles** de la tabla se resalta. Las estrellas binarias reales y los campos densos dan valores del 1 al 3 %,
muy por debajo del umbral. Esta regla es fija: no depende del nivel ni se edita en la vista Avanzada.

## El archivo de sesión `fits_organizer_session.json`

Todo lo que la app sabe de un objeto está en **`fits_organizer_session.json`, dentro de su Carpeta Raíz**, y en
ningún otro sitio. La carpeta del objeto lleva consigo su análisis y la app es portátil.

- **Si borras el JSON, la app no sabe nada de esa carpeta**: al reabrir, todas las tomas salen sin analizar, sin
  marcas y con los ajustes por defecto, **aunque existan `light/`, `all/` o `rejected/`**. La app no deduce el
  estado de la subcarpeta donde esté cada toma.
- Si el JSON y la subcarpeta no coinciden (por ejemplo, moviste a mano una toma Aceptada a `rejected/`), **manda el
  JSON**: la barra de estado lo avisa y ORGANIZE FILES la pone en su sitio.
- Se guarda solo (tras analizar, marcar, cambiar un ajuste, mover y al cerrar), de forma atómica. Abrir una carpeta
  sin JSON no lo crea. Si el archivo está dañado, se avisa y se conserva renombrado
  (`fits_organizer_session.corrupt-<fecha>.json`).
- Las tomas se reconocen aunque las muevas o renombres: por nombre + tamaño + fecha y, si no, por un hash rápido del
  primer y el último MB.
- Los FITS **nunca** se modifican.

Formato (resumido):

```jsonc
{
  "format": "fits-organizer-session",
  "schema": 2,
  "algo_version": 3,                 // versión del algoritmo de medida
  "app": "…", "saved_at": "…", "note": "…",
  "session": {
    "rejection": {                   // nivel y umbrales del panel de rechazo
      "level": 2,                    // 0 = Muy permisivo … 4 = Muy estricto
      "custom": false,               // true si hay umbrales editados en Avanzada
      "overrides": { "Ha": { "ecc_max": 0.6 } },
      "manual": { "focal_mm": null, "pixel_um": null, "aperture_mm": null,
                  "seeing_arcsec": null, "guide_rms_arcsec": null },
      "pierside_ecc": false
    },
    "filter_profile": {              // casilla «Usar perfil del filtro» y filtros confirmados
      "enabled": false,
      "assignments": { "OXYGENIII": { "id": "nb_oiii", "raw": "Oxygen III" } }
    },
    "optics": {                      // respuestas «¿corrector o reductor?» por tren óptico
      "trains": { "<focal>|<cámara>|<telescopio>": { "corrector": true, "label": "…" } },
      "central_pct": 50
    },
    "layout": "organized"            // "none" | "organized" | "all"
  },
  "ignore_overrides": {              // decisiones del diálogo «Archivos ignorados»
    "stacked/M42_L.fits": { "action": "frame", "name": "M42_L.fits", "size": 483840, "at": "…" }
  },
  "frames": [                        // una entrada por toma
    {
      "rel_path": "light/Ha/Light_M42_Ha_0001.fits",
      "name": "Light_M42_Ha_0001.fits", "size": 50112000, "mtime": 1733700000.0, "qhash": "…",
      "algo_version": 3, "analyzed_at": "…", "e_per_adu": 0.25,
      "metrics": { "fwhm": 3.1, "eccentricity": 0.42, "background": 812.0, "bg_rate": 2.7,
                   "star_count": 640, "snr": 210.0, "ecc_std": 0.06, "bg_noise": 9.8,
                   "regions": {…}, "zones": {…}, "doubles": { "frac": 0.012, "…": "…" }, "error": null },
      "header": { "filter_name": "Ha", "filter_raw": "H-alpha", "exptime": 300.0, "…": "…" },
      "state": { "useful": true, "manual": false, "source": null, "reasons": [] }
    }
  ]
}
```

`state.useful` es el estado (**true** = Aceptada, **false** = Rechazada), `state.manual` indica una marca ✋ y
`state.reasons` guarda los motivos del rechazo (como códigos, independientes del idioma). Los valores de ejemplo son ilustrativos.

**Migración**: las versiones anteriores al 2026-12-08 usaban `fits_analysis.json`. Al abrir una carpeta con ese
archivo, se renombra a `fits_organizer_session.json` y se recuperan sus métricas y estados; no se borra nada.

La app solo guarda en su propia carpeta (`app/`) `astro_library_settings.json`, con la librería, la última carpeta
revisada y el idioma de la interfaz. Nada de objetos.

## Archivos que la app ignora

La app trabaja solo con **tomas de captura**. Todo lo demás se queda donde está y nunca se analiza, se muestra, se
mueve ni se envía a la Papelera:

- **Archivos que no son FITS** (`.py`, `.txt`, `.xisf`, `.csv`…). Excepción: las vistas previas JPG/PNG con el mismo
  nombre que una toma, que ORGANIZE FILES mueve a `previews/`.
- **FITS apilados** (Astro Pixel Processor, PixInsight / WBPP, Siril, DeepSkyStacker, Sequator…), **intermedios
  procesados** (`pp_`, `r_pp_`), **masters de calibración** y FITS sin imagen.

Un FITS cuenta como apilado cuando suma **3 puntos o más con al menos una señal fuerte** del header (número de tomas
combinadas, claves de integración, HISTORY, software de procesado, EXPTIME total…). Una toma normal puntúa 0. El
botón **🚫 Ignorados: N** de la barra de estado muestra la lista con el motivo de cada uno, y ahí puedes forzar
**Tratar como toma** o **Ignorar** por archivo.

En el listado de la Biblioteca, los apilados, masters y procesados salen en cursiva y en otro color, con su tipo en la
columna **Filtro**, y no cuentan como tomas.

## Notas técnicas

- OSC: debayer *superpixel* (2×2 → 1 píxel RGB, mitad de resolución), rápido y sin artefactos. Respeta
  `XBAYROFF`/`YBAYROFF`. El análisis usa la luminancia 2×2 y da la FWHM en píxeles del sensor.
- FWHM = 2 × HFR (radio de media luz), exacto para un perfil gaussiano.
- STF estilo PixInsight: mediana y MAD sobre una submuestra, clip de sombras −2.8 MAD, fondo objetivo 0.25, por canal
  en color. Las imágenes de más de 3000 px se reducen para mostrarlas y se precargan las siguientes tomas.
- Los FITS ilegibles se marcan como Rechazadas y van a `rejected/` (nunca se borran solos).
- La lista ocupa 2/5 del ancho y el visor 3/5 (*Ver → Restablecer proporción*).

## Estructura del código

Todo el código está en el paquete `app/astro_library/` (se arranca con `python -m astro_library` desde `app/`). El núcleo no depende de Qt; la interfaz está en `main.py` y los diálogos.

| Archivo | Contenido |
|---|---|
| `library.py` / `library_window.py` | Biblioteca (pantalla principal): escaneo de la librería, árbol de carpetas, listado y botones |
| `library_preview.py` | Panel de vista previa de la pantalla principal |
| `structure.py` · `catalog.py` · `sessions.py` | Rutas de la librería, `library.db` (equipos y sesiones) y reparto de noches en sesiones |
| `catalog_backup.py` | Ubicación, respaldos y recuperación de `library.db` (sin Qt) |
| `library_ops.py` | Organizar las carpetas elegidas (sin Qt) |
| `repair.py` | Reescanear y organizar un objeto con archivos movidos a mano (sin Qt) |
| `library_delete.py` · `recycle_bin.py` | Enviar archivos y carpetas a la Papelera, nunca de forma permanente (sin Qt) |
| `main.py` | Ventana del Analizador, tema oscuro, tabla de tomas, resumen por filtro, visor Blink |
| `compare_dialog.py` · `star_align.py` · `frame_score.py` | Comparar con la mejor: ventana de cortina, alineación por estrellas y puntuación |
| `i18n.py` | Idioma de la interfaz: `tr(es, en)`, plurales, idioma del sistema |
| `fits_processor.py` | Lectura FITS, filtro / OSC, debayer, STF |
| `batch_analyzer.py` | Métricas por toma con `sep` (también coma por zonas y estrellas dobles) |
| `rejection.py` | Niveles, umbrales por filtro, estadística robusta y motivos de rechazo |
| `rejection_panel.py` | Panel de rechazo (Simple / Avanzada / Datos del equipo) |
| `equipment.py` | Tablas de filtros y cámaras, perfil del equipo (escala, FWHM esperado, ganancia) |
| `field_check.py` · `optics_dialog.py` | Coma, curvatura, inclinación y viñeteo; pregunta «¿corrector?» |
| `filter_names.py` · `filter_match.py` · `filter_dialog.py` | Nombre único de cada filtro, reconocimiento y diálogos |
| `importer.py` · `import_dialog.py` | Importar desde USB del ASIAIR / Stellavita o carpetas (núcleo sin Qt y diálogo) |
| `file_organizer.py` | `light/`, `all/` (con registro), `rejected/`, `previews/`, movimientos y Papelera |
| `analysis_cache.py` | JSON de sesión por carpeta (guardar, restaurar, migrar) |
| `stack_detect.py` · `ignored_dialog.py` | Detección de apilados, masters y no-FITS, y su diálogo |
| `workers.py` | Hilos, multiproceso del análisis y precarga del Blink |
| `app/data/` | `filters.json`, `cameras.json`, `telescopes.json` y su documentación (`README_data.md`) |
| `app/assets/` | Icono de la app (`.ico` Windows, `.png` ventana en macOS/Linux, `.icns` para la `.app` del Escritorio) |
| `app/tools/` | Scripts auxiliares: `make_icns.py` (regenera el `.icns`), `scan_doubles.py` (diagnóstico de solo lectura) |
| `app/tests/` | Pruebas y datos mínimos de sesiones reales (solo métricas, sin imágenes) |

## Pruebas

```bash
cd app
python -m pytest tests/test_libreria.py   # librería, sesiones, library.db y all/ (requiere pytest)
python -m pytest tests/test_catalog_backup.py   # respaldos, rotación, migración y recuperación del catálogo
python tests/test_session_import.py .     # «Importar a esta sesión», árbol con un solo filtro y restaurar (offscreen)
python tests/test_rejection_json.py .     # motor de rechazo con métricas reales, sin Qt ni FITS
python tests/test_i18n.py .               # ningún texto en español sin traducir; motivos en los dos idiomas
python tests/test_nina.py .               # nombres, plantillas de carpetas y encabezados de N.I.N.A.
python tests/test_search_catalog.py .     # búsqueda, carpeta de los diálogos y catálogo de telescopios (offscreen)
python tests/test_import_results.py .     # apilados → stacked/, procesadas → processed/ (offscreen)
python tests/test_session_rename.py .     # quitar el año del nombre de las sesiones: respaldo, deshacer, diálogo (offscreen)
python tests/test_import.py .             # núcleo de importación con carpetas sintéticas ASIAIR / Stellavita, sin Qt
```

Las demás pruebas de `tests/` usan Qt en modo offscreen (`QT_QPA_PLATFORM=offscreen`) y FITS sintéticos.

## Licencia

Copyright (c) 2026 AstroVandrac.

Astro Library se distribuye bajo la licencia **[PolyForm Noncommercial 1.0.0](../app/LICENSE)**. Puedes usarlo, estudiarlo,
modificarlo y compartirlo **para cualquier fin no comercial**: uso personal, afición, investigación, educación u
organizaciones sin ánimo de lucro. **No se permite el uso comercial** (venderlo, incluirlo en un producto o servicio
de pago, etc.) sin un permiso aparte del autor. Si lo redistribuyes, incluye el archivo `app/LICENSE` con su línea
`Required Notice`.

Ten en cuenta que, por esa restricción, esta licencia **no es «open source» según la definición de la OSI**: el código
es visible y se puede modificar, pero no para fines comerciales.

La app usa bibliotecas de terceros con sus propias licencias: PySide6 / Qt (LGPL v3), `sep` (LGPL v3 o posterior),
numpy y astropy (BSD), pyqtgraph (MIT), Send2Trash (BSD) y pywin32 (PSF). Sus textos y avisos están en
[`app/third_party_licenses/`](../app/third_party_licenses/README.md).
