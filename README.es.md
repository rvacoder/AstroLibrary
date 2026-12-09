<p align="center">
  <a href="README.md">English</a> | <b>Español</b>
</p>

<p align="center">
  <img src="assets/fits_organizer.png" alt="Icono de Fits Organizer" width="128">
</p>

<h1 align="center">Fits Organizer</h1>

<p align="center">
  Revisa, puntúa y organiza tus tomas FITS de astrofotografía antes de apilar.<br>
  Visor Blink · análisis de calidad en batch · rechazo por niveles · organización por filtro
</p>

<p align="center">
  <a href="LICENSE"><img alt="Licencia: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/licencia-PolyForm%20Noncommercial%201.0.0-orange"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-probado-success">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-probado-success">
</p>

---

**Fits Organizer** es una aplicación de escritorio para **Windows y macOS**, en Python + Qt (PySide6), para la fase más pesada de una sesión de
astrofotografía: mirar cientos de *lights*, quitar las malas y dejar el resto ordenado para apilar. Funciona con cámaras
**mono** (LRGB, SHO) y **color / OSC**, y está pensada para las carpetas que crean ASIAIR, NINA, StellaVita y similares.

La app mide cada toma (FWHM, excentricidad, SNR, fondo, estrellas…), propone qué tomas rechazar según tu equipo y la
estadística de la propia sesión, te deja revisarlas en un visor tipo **Blink** y, cuando decides, las mueve a
`organized/<FILTRO>/` o a `rejected/`. **Nunca borra ni sobrescribe nada**: lo rechazado puede ir a la Papelera del
sistema, que es recuperable.

> La interfaz está en **español e inglés** (selector arriba a la derecha de la pantalla principal). Los botones de movimiento
> (ORGANIZE FILES, SEND TO SINGLE FOLDER, REORGANIZE) son los mismos en los dos idiomas.
> *This README is also available in [English](README.md).*

## Índice

- [Idioma](#idioma)
- [Capturas](#capturas)
- [Características](#características)
- [Descargar (Windows)](#descargar-windows)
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

La app está en **español** e **inglés**. El idioma se elige en el desplegable de arriba a la derecha de la
Biblioteca (*Español* / *English*) y cambia al momento, sin reiniciar, con la misma carpeta base. La primera vez la app usa el idioma del
sistema (español si el sistema está en español; inglés en cualquier otro caso) y después recuerda tu elección en
`fits_organizer_settings.json`.

Los motivos de rechazo se guardan en `fits_organizer_session.json` como **códigos** (p. ej. `@ecc|v=0.73|lim=0.65`) y se
traducen al mostrarlos, así que una carpeta analizada en un idioma se lee bien en el otro. Los JSON antiguos, con los
motivos escritos en español, se convierten al abrirlos. Las notas de referencia de la tabla de filtros
(`data/filters.json`) solo están en español.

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

- **Biblioteca** como pantalla principal: tus objetos con sus tomas, integración, noches y calibración, y desde
  ella se importa y se organiza (uno o varios objetos a la vez).
- **Visor Blink** con Play/Pause, velocidad de 0.1 a 2 s, zoom y estiramiento automático estilo PixInsight (STF).
  Debayer *superpixel* para OSC.
- **Análisis batch en paralelo** con [`sep`](https://github.com/kbarbary/sep): FWHM, excentricidad, desviación de
  redondez, SNR, número de estrellas, fondo, ruido del fondo, BG Rate y **estrellas dobles** por salto del guiado.
- **Panel de rechazo** con 5 niveles (de *Muy permisivo* a *Muy estricto*), vista Avanzada con umbrales por filtro y
  límites calculados a partir de tu equipo (escala ″/px, filtro, cámara, seeing y guiado).
- **Detección de coma, curvatura e inclinación**: con objetivos sin corrector, mide en el centro de la imagen para no
  rechazar tomas buenas por culpa de las esquinas.
- **Marcas manuales ✋**: acepta o rechaza a mano cualquier toma; la marca se respeta al reanalizar, cambiar de nivel u
  organizar.
- **Importar** las tomas de la noche desde el USB del ASIAIR / Stellavita (automático) o cualquier carpeta (manual) a una
  carpeta base: una carpeta por objeto, biblioteca de calibración compartida, copiar o mover con seguridad y resumen antes de hacer nada.
- **Organización por filtro**: `organized/<FILTRO>/`, `all/` y `rejected/`, con nombres de filtro unificados
  (Blue/B → **B**, Hydrogen-alpha/Ha → **Ha**, Sulphur II/S → **SII**…).
- **Ignora** apilados, masters de calibración, intermedios procesados y archivos que no son FITS, para no moverlos
  por error. Las vistas previas JPG de ASIAIR se apartan a `previews/`.
- **Portátil**: todo lo que la app sabe de un objeto va en un JSON dentro de su propia carpeta. Puedes mover la
  carpeta de la app o la de los datos a otro PC.
- **Sin internet**: las tablas de filtros (53) y cámaras (67) viajan con la app en `data/`.

## Descargar (Windows)

No hace falta Python: descarga **`FitsOrganizer-<versión>-windows.zip`** desde la página de
[Releases](../../releases), descomprímelo donde quieras y haz doble clic en **`Fits Organizer.exe`**.

- **Windows SmartScreen** puede mostrar «Windows protegió su PC», porque el programa no está firmado. Pulsa
  **Más información → Ejecutar de todos modos**. Solo hace falta la primera vez.
- Es portable: tus preferencias (`fits_organizer_settings.json`) y tus filtros propios (`data/user_filters.json`) se
  guardan junto al `.exe`. Si esa carpeta es de solo lectura (por ejemplo `Archivos de programa`), van a
  `%APPDATA%\Fits Organizer`. Para actualizar, descomprime la versión nueva sobre la carpeta anterior o copia esos archivos.
- El `.exe` es **solo para Windows**. En **macOS** usa `run.command`, con Python 3.10–3.13 instalado (ver
  [Instalación](#instalación)).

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
- Dependencias (las instala `run.bat` o `pip`), en [`requirements.txt`](requirements.txt): PySide6, pyqtgraph, numpy,
  astropy, sep y Send2Trash.

## Instalación

### Windows: con `run.bat` (recomendado)

1. Descarga el repositorio (**Code → Download ZIP**) y descomprímelo donde quieras, o clónalo:
   ```bash
   git clone <url-del-repositorio> fits_organizer
   ```
2. Instala Python 3.10+ si no lo tienes (ver [Requisitos](#requisitos)).
3. Haz **doble clic en `run.bat`**.
   - **La primera vez** busca Python (prefiere 3.12, 3.13, 3.11 y 3.10 a través de `py`, y si no, `python`), crea el
     entorno `.venv\` dentro de la carpeta e instala `requirements.txt` ahí, con la caché de pip en `.cache\pip\`.
     Tarda unos minutos y muestra el progreso en una consola.
   - **Las siguientes veces** comprueba que el entorno funciona y abre la app directamente, sin consola.
   - Si cambia `requirements.txt`, instala solo lo necesario. Si `.venv` está roto (por ejemplo, copiaste la carpeta
     a otro PC), lo borra y lo vuelve a crear.
4. Opcional: haz **doble clic en `crear_acceso_directo.bat`** para crear «Fits Organizer» en el Escritorio, con su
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
sin `.venv` y `.cache` (pesan cientos de MB) y se reinstalará sola la primera vez.

### macOS: con `run.command` (recomendado)

1. Descarga el repositorio (**Code → Download ZIP**) y descomprímelo donde quieras (por ejemplo, en Documentos), o
   clónalo con `git clone <url-del-repositorio> fits_organizer`.
2. Instala Python 3.10–3.13 si no lo tienes (ver [Requisitos](#requisitos)). `run.command` busca `python3.12`,
   `python3.13`, `python3.11` y `python3.10` en el PATH, en `/Library/Frameworks/Python.framework` (python.org) y en
   Homebrew (`/opt/homebrew`, `/usr/local`). No usa el `python3` de Apple (es 3.9).
3. Haz **doble clic en `run.command`**. Se abre la Terminal:
   - **La primera vez** crea el entorno `.venv/` dentro de la carpeta e instala `requirements.txt` ahí, con la caché
     de pip en `.cache/pip/`. Tarda unos minutos.
   - **Las siguientes veces** abre la app directamente y puedes cerrar la ventana de la Terminal (la app sigue
     abierta). Igual que `run.bat`, reinstala solo si cambia `requirements.txt`, falta un paquete o `.venv` está roto.
   - Quita la marca de cuarentena de internet (`com.apple.quarantine`) de la carpeta de la app, para que macOS no
     vuelva a preguntar por los demás archivos.
4. Opcional: haz **doble clic en `crear_acceso_directo.command`** para crear **«Fits Organizer.app»** en el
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
  chmod +x run.command crear_acceso_directo.command
  ```
  (o, sin cambiar permisos, `bash run.command`).

Variantes de `run.command` (desde la Terminal, en la carpeta de la app):

```bash
./run.command                       # abre la app
./run.command "/Volumes/Data/M42"   # abre la app con esa carpeta
./run.command --console             # deja la app en primer plano para ver errores
./run.command --reinstall           # borra .venv y reinstala todo
```

El registro de la app abierta sin `--console` queda en `.cache/fits_organizer.log`. En el Mac, `Ctrl` de los atajos
es `⌘`, y **Salir** está en el menú de la app (`⌘Q`).

### Manual (Windows, macOS o Linux)

```bash
python -m venv .venv            # en macOS: python3.12 -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS:    source .venv/bin/activate
pip install -r requirements.txt
python -m fits_organizer       # o: python -m fits_organizer "/ruta/a/la/sesion"
```

### Construir tú mismo el ejecutable de Windows (opcional)

```bat
pip install -r requirements.txt -r requirements-build.txt
packaging\build_windows.bat 1.0.0    :: dist\Fits Organizer\ y FitsOrganizer-1.0.0-windows.zip
```

Usa [`packaging/fits_organizer.spec`](packaging/fits_organizer.spec) (PyInstaller, una carpeta). Con `FO_CONSOLE=1`
antes de construir sale una consola con los errores. El workflow de GitHub Actions
[`release.yml`](.github/workflows/release.yml) hace lo mismo al publicar un Release y le adjunta el `.zip`
(también se puede lanzar a mano desde la pestaña **Actions**: entonces solo deja el `.zip` como artefacto descargable).

## Guía de uso

La app abre en la **Biblioteca**, la pantalla principal. Trabaja con una **carpeta base** donde cada subcarpeta es un
objeto (`<base>/M42/`, `<base>/IC342/`…). Dentro de cada objeto busca, de forma recursiva, los archivos `.fits`, `.fit`
y `.fts`. La carpeta de cada objeto es su **Carpeta Raíz**.

- Desde la **Biblioteca** se importa y se organiza (mover archivos).
- Con **🔍 Revisar tomas** se abre la ventana de revisión de **un** objeto: visor Blink y análisis.

### La Biblioteca

![Biblioteca](screenshots/library.png)

- **📂 Abrir carpeta** elige la carpeta base. La app la recuerda y al arrancar empieza en ella. Si la carpeta elegida es
  un solo objeto (tiene su JSON de sesión o sus `Light/`, `organized/`…), la lista muestra solo ese objeto.
- Cada objeto muestra sus tomas, la integración total (suma de `EXPTIME`) por filtro, las tomas aceptadas / rechazadas /
  sin analizar (según su `fits_organizer_session.json`, si existe) y las noches (hora local − 12 h). Debajo, los lotes de
  calibración de `_Calibracion/` (Dark, DarkFlat, Flat, Bias).
- Selecciona uno o varios objetos (`Ctrl`/`⌘` o `Mayús` + clic). **Revisar tomas** (o doble clic) necesita exactamente
  uno; al cerrar esa ventana se vuelve a la Biblioteca con las cifras actualizadas. `F5` vuelve a leer la carpeta base.
- La lista en sí no escribe, mueve ni crea nada: solo se mueven archivos con los botones, tras confirmar.

### 0. Importar tomas nuevas (opcional)
**📥 Importar** (Ctrl+I), en la Biblioteca, trae las tomas de una noche desde el USB del ASIAIR / Stellavita, o desde cualquier carpeta, a tu
**carpeta base** de trabajo. Al pulsar el botón se pide primero la carpeta base: el selector se abre en la de la Biblioteca
y, si lo cancelas, no se importa nada.

- **Automático**: la app lista solo las **unidades externas** (USB, tarjeta SD, FireWire; en macOS también lo que el
  sistema declare como no interno, p. ej. Thunderbolt). Los discos NVMe/SATA internos, las unidades de red, las imágenes
  de disco y las unidades cuyo tipo no se pueda determinar nunca se recorren (para esos, modo Manual). Un SSD en carcasa
  USB cuenta como externo; en Windows una carcasa NVMe Thunderbolt se declara como NVMe y necesita el modo Manual. En
  esas unidades reconoce por contenido un **ASIAIR** (`ASIAIR/` con `Autorun/`, `Plan/` o `log/`) o un **Stellavita** (`StellaVita/`
  con `sequence/` o `flatassistant/`). Muestra los objetos, el tipo de toma (Light, Dark, Flat, DarkFlat, Bias), la cantidad,
  el tamaño y las noches, y permite marcar qué importar. Live, Preview, Video, los logs y las miniaturas se ignoran.
  El objeto sale de la carpeta (ASIAIR) o de la secuencia (Stellavita), porque ninguno escribe `OBJECT` en el FITS;
  `IC342`, `IC_342` e `IC 342` son el mismo objeto (y `M74` = `M_74` = `M 74`).
  **Cualquier otra unidad externa** con archivos FITS también aparece en la lista: se busca en
  toda la unidad en un hilo aparte (con progreso y botón Cancelar; se saltan carpetas del sistema como `System Volume
  Information` o `$RECYCLE.BIN`). El tipo sale de `IMAGETYP` (el prefijo Light/Dark/Flat/DarkFlat/Bias del nombre es el
  respaldo) y el objeto del nombre del archivo (`Light_M31_300s_…` → `M31`; catálogos M, NGC, IC, C, Sh2, LDN) o de una
  carpeta con nombre de catálogo. Las lights cuyo objeto no se deduce quedan como **Sin objeto**: haz doble clic en la
  fila y escribe el nombre antes de importar.
- **Manual**: arrastra carpetas o FITS a la zona grande, o haz clic en ella para elegir una carpeta (normalmente la del
  USB). Solo se usan `.fit`/`.fits`/`.fts`; el tipo sale de `IMAGETYP` y el objeto del nombre de la carpeta o del archivo.
- **Destino**: `<base>/<Objeto>/Light/` para las lights (cada carpeta de objeto es una Carpeta Raíz que puedes abrir) y una
  biblioteca de calibración compartida: `<base>/_Calibracion/Dark|DarkFlat|Bias/<fecha>_<exposición,gain,temp>/` y
  `<base>/_Calibracion/Flat/<fecha>_<filtro>/`. La calibración no se copia dentro de cada objeto ni se empareja sola (los
  darks de flats, escritos como `Dark Flat`, `DarkFlat` o `FlatDark`, son un tipo propio y no se mezclan con los darks);
  el resumen solo avisa si a las lights importadas les falta un filtro de flats (y sugiere el lote de flats más reciente
  de la biblioteca) o si los flats tienen otra medida que las lights.
- **Noche**: `DATE-OBS` (UTC) convertido a la zona horaria del PC; noche = fecha de (hora local − 12 h).
- **COPIAR ARCHIVOS / MOVER ARCHIVOS** y una casilla **ORGANIZAR**, las tres cubiertas por *Recordar mi elección* (se
  guarda en los ajustes de la app y siempre se puede cambiar).
- **Al terminar la importación** la app lista los objetos importados, todos marcados, y pregunta cuáles analizar. Los
  marcados se abren uno a uno y solo se analizan sus tomas nuevas (se conserva el análisis previo); al terminar se
  vuelve a la Biblioteca. Con ORGANIZAR marcada, además cada uno se organiza con ORGANIZE FILES según su nivel de rechazo (aceptadas →
  `organized/`, rechazadas → `rejected/`). Si hace falta confirmar un filtro o la pregunta corrector/reductor, se
  pregunta una vez por objeto. *No analizar* solo cierra el diálogo.
    MOVER vacía el USB: cada archivo se copia a un `.part`, se verifica (tamaño y encabezado legible), se renombra y solo
  entonces se borra de la unidad. Nunca se sobrescribe: mismo nombre y tamaño se salta (cuenta también un archivo que ya
  esté en el objeto, aunque lo hayas organizado), mismo nombre con otro tamaño recibe el sufijo `_1`. Si algo falla, ese
  archivo se queda en la unidad. Solo se eliminan carpetas vacías dentro de las carpetas de imágenes importadas; los
  logs y otras carpetas no se tocan.
- Siempre se muestra un **resumen** (objetos, noches, archivos, tamaño, espacio libre, qué se salta, copiar o mover) antes
  de hacer nada, y se bloquea si no hay espacio suficiente. El progreso muestra la velocidad y se puede cancelar en
  cualquier momento sin dejar archivos a medias. Cada importación anota lo que hizo en `<base>/_Importaciones/`.

![Importar: qué importar](screenshots/en/import_select.png)
![Importar: resumen](screenshots/en/import_summary.png)

### 1. Revisar tomas
Selecciona un objeto y pulsa **🔍 Revisar tomas**. Se lee el header de cada toma: `FILTER`, `BAYERPAT`, `EXPTIME`,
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
| `F5` | Recargar la carpeta |
| `Ctrl+W` (`⌘W`) | Volver a la Biblioteca |

El clic derecho en la lista ofrece además «Mostrar en el Explorador/Finder», «Copiar nombre» y «Copiar ruta completa».

### 4. Organizar (en la Biblioteca)

Organizar **no es lo mismo que analizar**: se puede ordenar sin haber analizado. Los botones actúan sobre los objetos
seleccionados, cada uno con su propio nivel de rechazo y sus ajustes. Antes de mover nada se muestra un **resumen por
objeto** y hay que confirmarlo.

| Botón | Sin análisis | Con análisis o marcas ✋ |
|---|---|---|
| **ORGANIZE FILES** | Todas las tomas → `organized/<FILTRO>/` | Aceptadas → `organized/<FILTRO>/`, Rechazadas → `rejected/` |
| **SEND TO SINGLE FOLDER** | Aceptadas → `all/` (tras organizar) | Igual, y las Rechazadas → `rejected/` |
| **REORGANIZE** | Vuelta de `all/` a `organized/<FILTRO>/` | Igual |
| **🗑 Enviar Rechazadas a la Papelera** | No hay rechazadas | Solo las Rechazadas, a la papelera del sistema (recuperable) |

- ORGANIZE FILES lleva además las vistas previas JPG/PNG de las tomas a `previews/`.
- Un FITS ilegible cuenta como rechazado y va a `rejected/`.
- Los darks, flats o bias sueltos dentro de la carpeta de un objeto no son tomas suyas: no se mueven.
- Una carpeta que contiene otros objetos, o con el JSON de sesión dañado, no se toca.
- Cualquier botón de movimiento coloca **todas** las tomas según su estado actual, así que puedes cambiar marcas después
  de organizar y volver a pulsarlo. Si un nombre ya existe en el destino, se añade `_1`, `_2`…

Resultado típico:

```
M42/
├── fits_organizer_session.json     ← lo que la app sabe de este objeto
├── organized/
│   ├── Ha/
│   ├── OIII/
│   └── SII/
├── all/                            ← vacía salvo con SEND TO SINGLE FOLDER
├── rejected/
└── previews/                       ← JPG de vista previa de ASIAIR, si los hay
```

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
probable y permite confirmarlo, elegir otro, crear uno nuevo (se guarda en `data/user_filters.json`) u omitirlo.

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
  marcas y con los ajustes por defecto, **aunque existan `organized/`, `all/` o `rejected/`**. La app no deduce el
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
      "rel_path": "organized/Ha/Light_M42_Ha_0001.fits",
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

La app solo guarda en su propia carpeta `fits_organizer_settings.json`, con la carpeta base, la última carpeta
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

## Notas técnicas

- OSC: debayer *superpixel* (2×2 → 1 píxel RGB, mitad de resolución), rápido y sin artefactos. Respeta
  `XBAYROFF`/`YBAYROFF`. El análisis usa la luminancia 2×2 y da la FWHM en píxeles del sensor.
- FWHM = 2 × HFR (radio de media luz), exacto para un perfil gaussiano.
- STF estilo PixInsight: mediana y MAD sobre una submuestra, clip de sombras −2.8 MAD, fondo objetivo 0.25, por canal
  en color. Las imágenes de más de 3000 px se reducen para mostrarlas y se precargan las siguientes tomas.
- Los FITS ilegibles se marcan como Rechazadas y van a `rejected/` (nunca se borran solos).
- La lista ocupa 2/5 del ancho y el visor 3/5 (*Ver → Restablecer proporción*).

## Estructura del código

Todo el código está en el paquete `fits_organizer/` (se arranca con `python -m fits_organizer`); las carpetas del final
de la tabla están en la raíz. El núcleo no depende de Qt; la interfaz está en `main.py` y los diálogos.

| Archivo | Contenido |
|---|---|
| `library.py` / `library_window.py` | Biblioteca (pantalla principal): escaneo de la carpeta base, árbol y botones |
| `library_ops.py` | Organizar y Papelera sobre los objetos seleccionados (sin Qt) |
| `main.py` | Ventana de revisión, tema oscuro, tabla de tomas, resumen por filtro, visor Blink |
| `i18n.py` | Idioma de la interfaz: `tr(es, en)`, plurales, idioma del sistema |
| `fits_processor.py` | Lectura FITS, filtro / OSC, debayer, STF |
| `batch_analyzer.py` | Métricas por toma con `sep` (también coma por zonas y estrellas dobles) |
| `rejection.py` | Niveles, umbrales por filtro, estadística robusta y motivos de rechazo |
| `rejection_panel.py` | Panel de rechazo (Simple / Avanzada / Datos del equipo) |
| `equipment.py` | Tablas de filtros y cámaras, perfil del equipo (escala, FWHM esperado, ganancia) |
| `field_check.py` · `optics_dialog.py` | Coma, curvatura, inclinación y viñeteo; pregunta «¿corrector?» |
| `filter_names.py` · `filter_match.py` · `filter_dialog.py` | Nombre único de cada filtro, reconocimiento y diálogos |
| `importer.py` · `import_dialog.py` | Importar desde USB del ASIAIR / Stellavita o carpetas (núcleo sin Qt y diálogo) |
| `import_log.py` | Registro de cada importación y cómo deshacerla |
| `file_organizer.py` | `organized/`, `all/`, `rejected/`, `previews/`, movimientos y Papelera |
| `analysis_cache.py` | JSON de sesión por carpeta (guardar, restaurar, migrar) |
| `stack_detect.py` · `ignored_dialog.py` | Detección de apilados, masters y no-FITS, y su diálogo |
| `workers.py` | Hilos, multiproceso del análisis y precarga del Blink |
| `data/` | `filters.json`, `cameras.json` y su documentación (`README_data.md`) |
| `assets/` | Icono de la app (`.ico` Windows, `.png` ventana en macOS/Linux, `.icns` para la `.app` del Escritorio) |
| `packaging/` | Spec de PyInstaller, punto de entrada y `build_windows.bat` del ejecutable de Windows |
| `tools/` | Scripts auxiliares: `make_icns.py` (regenera el `.icns`), `scan_doubles.py` (diagnóstico de solo lectura) |
| `tests/` | Pruebas y datos mínimos de sesiones reales (solo métricas, sin imágenes) |

## Pruebas

```bash
python tests/test_rejection_json.py .     # motor de rechazo con métricas reales, sin Qt ni FITS
python tests/test_i18n.py .               # ningún texto en español sin traducir; motivos en los dos idiomas
python tests/test_import.py .             # núcleo de importación con carpetas sintéticas ASIAIR / Stellavita, sin Qt
python tests/test_import_undo.py .        # registro de importación y deshacer (copiar y mover), sin Qt
```

Las demás pruebas de `tests/` usan Qt en modo offscreen (`QT_QPA_PLATFORM=offscreen`) y FITS sintéticos.

**Desarrolladores:** con `"test_mode": true` en `fits_organizer_settings.json` aparece un botón *Deimportar* que deshace
la última importación (usando su registro), para probar el flujo de importación las veces que haga falta.

## Licencia

Copyright (c) 2026 Vandrac.

Fits Organizer se distribuye bajo la licencia **[PolyForm Noncommercial 1.0.0](LICENSE)**. Puedes usarlo, estudiarlo,
modificarlo y compartirlo **para cualquier fin no comercial**: uso personal, afición, investigación, educación u
organizaciones sin ánimo de lucro. **No se permite el uso comercial** (venderlo, incluirlo en un producto o servicio
de pago, etc.) sin un permiso aparte del autor. Si lo redistribuyes, incluye el archivo `LICENSE` con su línea
`Required Notice`.

Ten en cuenta que, por esa restricción, esta licencia **no es «open source» según la definición de la OSI**: el código
es visible y se puede modificar, pero no para fines comerciales.
