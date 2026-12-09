<p align="center">
  <b>English</b> | <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img src="assets/fits_organizer.png" alt="Fits Organizer icon" width="128">
</p>

<h1 align="center">Fits Organizer</h1>

<p align="center">
  Review, score and organize your astrophotography FITS frames before stacking.<br>
  Blink viewer · batch quality analysis · level-based rejection · organization by filter
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-orange"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-tested-success">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-tested-success">
</p>

---

**Fits Organizer** is a desktop application for **Windows and macOS**, written in Python + Qt (PySide6), for the most
tedious part of an astrophotography session: looking through hundreds of *lights*, removing the bad ones and leaving
the rest ready to stack. It works with **mono** cameras (LRGB, SHO) and **color / OSC** cameras, and it is designed for
the folders created by ASIAIR, NINA, StellaVita and similar tools.

The app measures every frame (FWHM, eccentricity, SNR, background, stars…), suggests which frames to reject based on
your equipment and on the statistics of the session itself, lets you review them in a **Blink**-style viewer and, when
you decide, moves them to `organized/<FILTER>/` or to `rejected/`. **It never deletes or overwrites anything**:
rejected frames can go to the system Trash, where they can be recovered.

> The interface is available in **English and Spanish** (selector at the top right of the main screen). The move buttons
> (ORGANIZE FILES, SEND TO SINGLE FOLDER, REORGANIZE) are the same in both languages.
> *Este README también está en [español](README.es.md).*

## Contents

- [Language](#language)
- [Screenshots](#screenshots)
- [Features](#features)
- [Download (Windows)](#download-windows)
- [Requirements](#requirements)
- [Installation](#installation)
- [User guide](#user-guide)
- [How it decides what to reject](#how-it-decides-what-to-reject)
- [The session file `fits_organizer_session.json`](#the-session-file-fits_organizer_sessionjson)
- [Files the app ignores](#files-the-app-ignores)
- [Technical notes](#technical-notes)
- [Code structure](#code-structure)
- [Tests](#tests)
- [License](#license)

## Language

The app is available in **English** and **Spanish**. Pick the language in the drop-down at the top right of the Library
(*English* / *Español*). It switches immediately, without restarting, with the same base folder. On first launch the app follows the
system language (Spanish if the system is in Spanish, English otherwise) and then remembers your choice in
`fits_organizer_settings.json`.

Rejection reasons are stored in `fits_organizer_session.json` as language-neutral **codes** (e.g.
`@ecc|v=0.73|lim=0.65`) and are translated when shown, so a folder analyzed in one language reads correctly in the
other. Older JSON files, with the reasons written in Spanish, are converted when opened. The reference notes of the
filter table (`data/filters.json`) are only in Spanish.

## Screenshots

**Rejection panel, Simple view:** five levels with a preview of how many frames each one would reject.

![Rejection panel, Simple view](screenshots/en/panel_simple.png)

**Advanced view:** editable per-filter thresholds and the robust statistics of the session.

![Rejection panel, Advanced view](screenshots/en/panel_advanced.png)

**Equipment data:** what the app worked out from the FITS header and from its local filter and camera tables.

![Rejection panel, Equipment data](screenshots/en/panel_equipment.png)

<table>
  <tr>
    <td width="55%"><img src="screenshots/en/table_rejection_reason.png" alt="Highlighted rejection-reason cell"></td>
    <td><img src="screenshots/seleccion_estado.png" alt="Row colors by status"></td>
  </tr>
  <tr>
    <td>Rejected frames are shown in red, with the cell of the metric that caused the rejection highlighted.</td>
    <td>The selected row keeps the color of its status (Accepted, Rejected or manual mark ✋).</td>
  </tr>
</table>

*Screenshots made with synthetic FITS files.*

## Features

- **Library** as the main screen: your targets with their frames, integration, nights and calibration, and from it
  you import and organize (one or several targets at once).
- **Blink viewer** with Play/Pause, speed from 0.1 to 2 s, zoom and PixInsight-style automatic stretch (STF).
  *Superpixel* debayer for OSC.
- **Parallel batch analysis** with [`sep`](https://github.com/kbarbary/sep): FWHM, eccentricity, roundness deviation,
  SNR, star count, background, background noise, BG Rate and **double stars** caused by guiding jumps.
- **Rejection panel** with 5 levels (from *Very permissive* to *Very strict*), an Advanced view with per-filter
  thresholds, and limits computed from your equipment (″/px scale, filter, camera, seeing and guiding).
- **Coma, field curvature and tilt detection**: with lenses or telescopes without a corrector, it measures the center
  of the image so that good frames are not rejected because of the corners.
- **Manual marks ✋**: accept or reject any frame by hand; the mark is kept when you reanalyze, change the level or
  organize.
- **Import** the night's frames from the ASIAIR / Stellavita USB drive (automatic) or any folder (manual) into a base
  folder: one folder per target, a shared calibration library, safe copy or move and a summary before doing anything.
- **Organization by filter**: `organized/<FILTER>/`, `all/` and `rejected/`, with unified filter names
  (Blue/B → **B**, Hydrogen-alpha/Ha → **Ha**, Sulphur II/S → **SII**…).
- **Ignores** stacked images, calibration masters, processed intermediates and non-FITS files, so they are never moved
  by mistake. ASIAIR JPG previews are set aside in `previews/`.
- **Portable**: everything the app knows about a target lives in a JSON file inside its own folder. You can move the
  app folder or the data folder to another computer.
- **No internet needed**: the filter (53) and camera (67) tables ship with the app in `data/`.

## Download (Windows)

No Python needed: download **`FitsOrganizer-<version>-windows.zip`** from the
[Releases](../../releases) page, unzip it anywhere and double-click **`Fits Organizer.exe`**.

- **Windows SmartScreen** may show "Windows protected your PC", because the program is not code-signed. Click
  **More info → Run anyway**. You only need to do it once.
- It is portable: your preferences (`fits_organizer_settings.json`) and your own filters (`data/user_filters.json`) are
  saved next to the `.exe`. If that folder is read-only (for example `Program Files`), they go to
  `%APPDATA%\Fits Organizer` instead. To update, unzip the new version over the old folder, or copy those files across.
- The `.exe` is **for Windows only**. On **macOS** use `run.command`, with Python 3.10–3.13 installed (see
  [Installation](#installation)).

## Requirements

- **Python 3.10 to 3.13** (3.12 recommended). `sep` does not publish packages for Python 3.14 yet.
  - Windows: <https://www.python.org/downloads/windows/> or `winget install Python.Python.3.12`.
  - macOS: <https://www.python.org/downloads/macos/> (*universal2* installer, works on Intel and Apple Silicon) or
    `brew install python@3.12`.
- **Windows 10/11** (tested) or **macOS 11 Big Sur or later, Intel or Apple Silicon** (M1, M2…). Every dependency has
  prebuilt packages for both kinds of Mac; on macOS 11–13 pip picks a compatible PySide6 version on its own (the newest
  ones require macOS 14).

> **macOS: tested on a real Mac** with the `run.command` launcher, which requires Python 3.10–3.13 to be installed.
> Bug reports are welcome.
- Dependencies (installed by `run.bat` or `pip`), in [`requirements.txt`](requirements.txt): PySide6, pyqtgraph, numpy,
  astropy, sep and Send2Trash.

## Installation

### Windows: with `run.bat` (recommended)

1. Download the repository (**Code → Download ZIP**) and unzip it wherever you like, or clone it:
   ```bash
   git clone <repository-url> fits_organizer
   ```
2. Install Python 3.10+ if you don't have it (see [Requirements](#requirements)).
3. **Double-click `run.bat`**.
   - **The first time** it looks for Python (it prefers 3.12, 3.13, 3.11 and 3.10 through `py`, and otherwise
     `python`), creates the `.venv\` environment inside the folder and installs `requirements.txt` there, with the pip
     cache in `.cache\pip\`. It takes a few minutes and shows the progress in a console.
   - **Later launches** check that the environment works and open the app directly, without a console.
   - If `requirements.txt` changes, it installs only what is needed. If `.venv` is broken (for example, you copied the
     folder to another computer), it deletes it and creates it again.
4. Optional: **double-click `crear_acceso_directo.bat`** to create a "Fits Organizer" shortcut on the Desktop, with its
   icon. From there you can pin it to Start or to the taskbar. If you move the app folder, run it again.

`run.bat` variants:

```bat
run.bat                      :: opens the app
run.bat "D:\Sessions\M42"    :: opens the app with that folder
run.bat --console            :: opens with a console to see errors (if the app does not show up)
run.bat --reinstall          :: deletes .venv and reinstalls everything
```

`run.bat` uses paths relative to itself, so you can move or copy the folder. To take it to another computer, copy it
without `.venv` and `.cache` (they weigh hundreds of MB) and it will reinstall itself on first launch.

### macOS: with `run.command` (recommended)

1. Download the repository (**Code → Download ZIP**) and unzip it wherever you like (for example, in Documents), or
   clone it with `git clone <repository-url> fits_organizer`.
2. Install Python 3.10–3.13 if you don't have it (see [Requirements](#requirements)). `run.command` looks for
   `python3.12`, `python3.13`, `python3.11` and `python3.10` in the PATH, in `/Library/Frameworks/Python.framework`
   (python.org) and in Homebrew (`/opt/homebrew`, `/usr/local`). It does not use Apple's `python3` (it is 3.9).
3. **Double-click `run.command`**. Terminal opens:
   - **The first time** it creates the `.venv/` environment inside the folder and installs `requirements.txt` there,
     with the pip cache in `.cache/pip/`. It takes a few minutes.
   - **Later launches** open the app directly, and you can close the Terminal window (the app stays open). Like
     `run.bat`, it only reinstalls if `requirements.txt` changes, a package is missing or `.venv` is broken.
   - It removes the internet quarantine flag (`com.apple.quarantine`) from the app folder, so macOS does not ask again
     about the other files.
4. Optional: **double-click `crear_acceso_directo.command`** to create **"Fits Organizer.app"** on the Desktop, with
   its icon. Open it without Terminal and drag it to the Dock or to Applications if you like. If dependencies still need
   to be installed, it opens `run.command` in Terminal so you can see the progress. If you move the app folder, run it
   again.

**The first time you open it, macOS may block it** because it comes from the internet and is not signed:

- **Right-click (or Control-click) `run.command` → Open → Open**. You only need to do this once.
- On macOS 15 Sequoia or later that shortcut is gone: try to open it, close the warning and go to
  **System Settings → Privacy & Security → "Open Anyway"**.
- If it says you **don't have permission** or nothing happens, the file lost its execute permission when it was
  unzipped. Open Terminal in the folder and run:
  ```bash
  chmod +x run.command crear_acceso_directo.command
  ```
  (or, without changing permissions, `bash run.command`).

`run.command` variants (from Terminal, in the app folder):

```bash
./run.command                       # opens the app
./run.command "/Volumes/Data/M42"   # opens the app with that folder
./run.command --console             # keeps the app in the foreground to see errors
./run.command --reinstall           # deletes .venv and reinstalls everything
```

When the app is opened without `--console`, its log goes to `.cache/fits_organizer.log`. On the Mac, the `Ctrl` of the
shortcuts is `⌘`, and **Quit** is in the app menu (`⌘Q`).

### Manual (Windows, macOS or Linux)

```bash
python -m venv .venv            # on macOS: python3.12 -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS:    source .venv/bin/activate
pip install -r requirements.txt
python -m fits_organizer       # or: python -m fits_organizer "/path/to/session"
```

### Build the Windows executable yourself (optional)

```bat
pip install -r requirements.txt -r requirements-build.txt
packaging\build_windows.bat 1.0.0    :: dist\Fits Organizer\ and FitsOrganizer-1.0.0-windows.zip
```

It uses [`packaging/fits_organizer.spec`](packaging/fits_organizer.spec) (PyInstaller, one folder). Set `FO_CONSOLE=1`
before building to get a console with the errors. The GitHub Actions workflow
[`release.yml`](.github/workflows/release.yml) does the same when a Release is published and attaches the `.zip` to it
(you can also run it by hand from the **Actions** tab: it then only leaves the `.zip` as a downloadable artifact).

## User guide

The app opens in the **Library**, the main screen. It works with a **base folder** in which each subfolder is a target
(`<base>/M42/`, `<base>/IC342/`…). Inside each target it searches recursively for `.fits`, `.fit` and `.fts` files.
The folder of each target is its **Root Folder**.

- From the **Library** you import and organize (move files).
- **🔍 Review frames** opens the review window of **one** target: Blink viewer and analysis.

### The Library

![Library](screenshots/en/library.png)

- **📂 Open Folder** chooses the base folder. The app remembers it and starts there next time. If the chosen folder is a
  single target (it has its session JSON or its `Light/`, `organized/`… folders), the list shows just that target.
- Each target shows its frames, total integration (sum of `EXPTIME`) per filter, accepted / rejected / not analyzed
  frames (from its `fits_organizer_session.json`, if any) and nights (local time − 12 h). Below, the calibration batches
  in `_Calibracion/` (Dark, DarkFlat, Flat, Bias).
- Select one or several targets (`Ctrl`/`⌘` or `Shift` + click). **Review frames** (or a double-click) needs exactly one;
  closing that window brings you back to the Library with updated figures. `F5` reads the base folder again.
- The list itself never writes, moves or creates anything: files are only moved by the buttons, after you confirm.

### 0. Import new frames (optional)
**📥 Import** (Ctrl+I), in the Library, brings the frames of a night from the ASIAIR / Stellavita USB drive, or from any folder, into your
working **base folder**. Pressing the button first asks for the base folder: the folder picker opens on the Library's one,
and cancelling it imports nothing.

- **Automatic**: the app lists only **external drives** (USB, SD card, FireWire; on macOS also anything the system
  reports as not internal, such as Thunderbolt). Internal NVMe/SATA disks, network drives, disk images and drives whose
  type cannot be determined are never searched (use Manual mode for those). An SSD in a USB enclosure counts as
  external; on Windows a Thunderbolt NVMe enclosure reports itself as NVMe, so it needs Manual mode. On those drives it
  recognizes by content an **ASIAIR** (`ASIAIR/` with `Autorun/`, `Plan/` or `log/`) or a **Stellavita**
  (`StellaVita/` with `sequence/` or `flatassistant/`). It shows the targets, the kind of frame (Light, Dark, Flat,
  DarkFlat, Bias), the number of files, size and nights, and lets you tick what to import. Live, Preview, Video, logs and
  thumbnails are ignored. The object name comes from the folder (ASIAIR) or the sequence (Stellavita), because neither
  writes `OBJECT` in the FITS; `IC342`, `IC_342` and `IC 342` are the same object (also `M74` = `M_74` = `M 74`).
  **Any other external drive** that contains FITS files is listed too: the whole drive is
  searched in a background thread (with progress and a Cancel button; system folders such as `System Volume
  Information` or `$RECYCLE.BIN` are skipped). The kind comes from `IMAGETYP` (the name prefix Light/Dark/Flat/DarkFlat/Bias is
  the fallback) and the object from the file name (`Light_M31_300s_…` → `M31`, catalogs M, NGC, IC, C, Sh2, LDN), or
  from a catalog-named folder. Lights whose object cannot be deduced are grouped as **No object**: double-click the
  row and type the name before importing.
- **Manual**: drop folders or FITS files on the big area, or click it to choose a folder (usually the USB drive).
  Only `.fit`/`.fits`/`.fts` are used; the kind comes from `IMAGETYP`, the object from the folder or file name.
- **Where it goes**: `<base>/<Object>/Light/` for lights (each object folder is a Root Folder you can open), and a shared
  calibration library: `<base>/_Calibracion/Dark|DarkFlat|Bias/<date>_<exposure,gain,temp>/` and
  `<base>/_Calibracion/Flat/<date>_<filter>/`. Calibration is not copied into each object and is never paired
  automatically (dark flats, written as `Dark Flat`, `DarkFlat` or `FlatDark`, are their own
  type and are never mixed with darks); the summary only warns when the imported lights have a filter without flats (suggesting the most
  recent flat batch in the library) or when flats have a different size than the lights.
- **Night**: `DATE-OBS` (UTC) converted to your computer's time zone; night = date of (local time − 12 h).
- **COPY FILES / MOVE FILES** and an **ORGANIZE** checkbox, all three covered by *Remember my choice* (stored in the app
  settings, you can change it any time).
- **When the import ends** the app lists the imported objects, all ticked, and asks which ones to analyze. The ticked
  ones are opened one by one and only their new frames are analyzed (the previous analysis is kept); when it ends you are
  back in the Library. With ORGANIZE ticked, each one is also organized with ORGANIZE FILES using its rejection level (accepted →
  `organized/`, rejected → `rejected/`). If a filter or the corrector/reducer question needs confirming, it is asked
  once per object. *Do not analyze* just closes the dialog.
    MOVE empties the USB drive: each file is copied to a `.part`, verified (size and readable header), renamed, and only
  then deleted from the drive. Nothing is ever overwritten: same name and size is skipped (a file already in the
  object, even if you organized it, counts), same name with another size gets a `_1` suffix. If anything fails, that
  file stays on the drive. Only empty folders inside the imported image folders are removed; logs and other folders
  are never touched.
- A **summary** (targets, nights, files, size, free space, what is skipped, copy or move) is always shown before doing
  anything, and the import is blocked if there is not enough free space. The progress shows speed and can be
  cancelled at any time without leaving partial files. Each import writes a record of what it did in
  `<base>/_Importaciones/`.

![Import: choose what to import](screenshots/en/import_select.png)
![Import: summary](screenshots/en/import_summary.png)

### 1. Review frames
Select a target and press **🔍 Review frames**. The headers of every frame are read: `FILTER`, `BAYERPAT`, `EXPTIME`,
`CCD-TEMP`/`SET-TEMP` and, for the equipment, `INSTRUME`, `FOCALLEN`, `XPIXSZ`, `XBINNING`, `GAIN`, `EGAIN`, `PIERSIDE`
and `APTDIA`. A frame without `FILTER` (or with `None` / `No Filter`) is treated as **OSC**. **← Library** goes back to
the main screen. You can also start the app with a target folder as an argument to go straight to it.

### 2. Run Batch Analysis
It measures every frame in parallel and labels it **Accepted** or **Rejected** according to the level of the rejection
panel (`🎚 Rejection: …` in the top bar, or `Ctrl+R` / `⌘R`). Hover over a row to see the rejection reasons.

- If you reopen a folder that was already analyzed, the metrics are restored from the session JSON without measuring
  again. Only new or modified frames are measured, and the status bar tells you (*3 new frames, 1 modified and 2
  deleted*).
- Once every frame has been measured, the button becomes **↻ Reanalyze**, which measures everything again (it asks for
  confirmation; manual marks are kept).
- Changing the level or the thresholds does **not** require reanalyzing.

Below the list, the **Analysis summary by filter** shows, per filter, the total, accepted, rejected, % rejected and
manual marks. Click a row to see only that filter; click TOTAL to see them all. The **All · Accepted · Rejected**
buttons filter the list by status.

### 3. Review with Blink

| Key | Action |
|---|---|
| `Space` / `X` | Toggle Accepted / Rejected (becomes a manual mark ✋) |
| `←` / `→` | Previous / next frame |
| `P` | Play / Pause |
| `F` | Reset View (fit the image) |
| `Del` (Windows) · `⌫` or `⌘⌫` (macOS) | Send the selected frame to the Trash (asks for confirmation; Enter accepts) |
| `Ctrl+R` (`⌘R` on macOS) | Rejection panel |
| `Ctrl+Shift+A` / `Ctrl+Shift+R` (`⌘⇧A` / `⌘⇧R`) | Accept / Reject manually |
| `Ctrl+Shift+Z` (`⌘⇧Z`) | Remove the manual mark |
| `F5` | Reload the folder |
| `Ctrl+W` (`⌘W`) | Back to the Library |

Right-clicking the list also offers "Show in Explorer/Finder", "Copy name" and "Copy full path".

### 4. Organize (in the Library)

Organizing is **not the same as analyzing**: you can sort files without having analyzed them. The buttons act on the
selected targets, each with its own rejection level and settings. Before anything moves, a **summary per target** is
shown and you have to confirm it.

| Button | Without analysis | With analysis or ✋ marks |
|---|---|---|
| **ORGANIZE FILES** | Every frame → `organized/<FILTER>/` | Accepted → `organized/<FILTER>/`, Rejected → `rejected/` |
| **SEND TO SINGLE FOLDER** | Accepted → `all/` (after organizing) | Same, and Rejected → `rejected/` |
| **REORGANIZE** | Back from `all/` to `organized/<FILTER>/` | Same |
| **🗑 Send Rejected to Trash** | There are no rejected frames | Only the Rejected ones, to the system Trash (recoverable) |

- ORGANIZE FILES also moves the JPG/PNG previews of the frames to `previews/`.
- An unreadable FITS counts as rejected and goes to `rejected/`.
- Loose darks, flats or bias inside a target folder are not its frames: they are not moved.
- A folder that contains other targets, or with a damaged session JSON, is left untouched.
- Every move button places **all** frames according to their current status, so you can change marks after organizing
  and press it again. If a name already exists at the destination, `_1`, `_2`… is appended.

Typical result:

```
M42/
├── fits_organizer_session.json     ← what the app knows about this target
├── organized/
│   ├── Ha/
│   ├── OIII/
│   └── SII/
├── all/                            ← empty unless you use SEND TO SINGLE FOLDER
├── rejected/
└── previews/                       ← ASIAIR JPG previews, if any
```

### Accept or reject by hand (✋)
`Space`/`X`, the checkbox, the right-click menu or *Edit → Accept / Reject manually* set the status of a frame with the
**✋ Manual** mark. That mark is kept when you reanalyze, change the level, organize and reopen the folder, and it is
useful, for example, to rescue a frame from `rejected/`. *Edit → Reset all manual marks…* removes them all.

### Field coma and lenses without a corrector
With camera lenses or telescopes without a corrector, the stars in the corners are elongated in every frame. The app
also measures the center and the zones of the field, tells apart coma, sensor tilt and guiding trails, and, if there is
coma, evaluates FWHM, eccentricity and SNR only in the **central 50 %** (40 % or 60 % in *Edit → Corrector / central
region…*). The first time it detects this on a piece of equipment it asks whether you use a corrector or reducer and
remembers the answer.

### Filter profile (optional)
The **Use filter profile** checkbox (off by default) makes the limits use the wavelength, bandwidth and type of each
filter. If a `FILTER` name is not recognized, a dialog suggests the most likely filter and lets you confirm it, pick
another one, create a new one (saved in `data/user_filters.json`) or skip it.

## How it decides what to reject

The limits come from two layers, per filter:

1. **Equipment**: maximum eccentricity and maximum FWHM in arcseconds, computed from the ″/px scale, the typical
   seeing at the filter's wavelength, guiding and diffraction.
2. **Session**: robust median ± k·σ of each metric in that filter (with 4 frames or more), to catch clouds, Moon,
   twilight, focus loss or bad guiding compared with the other frames of the night.

The chosen level (Very permissive, Permissive, Normal, Strict, Very strict) adjusts those factors. Nothing changes
until you press **Apply** in the panel, and the level is saved in the session JSON of each folder.

**Double-star rule.** If a guiding jump leaves **every star duplicated** with the same offset across the whole frame,
the frame is rejected **at any level**: double stars across the whole frame are never acceptable. Among the 300
brightest stars, the app looks for a copy of each one at the same vector; if at least **25 %** have one, the frame is
rejected with the reason *Double stars (guiding jump): 97 % of the stars repeated at 17 px*, and the **Doubles** cell
of the table is highlighted. Real binary stars and dense fields give values of 1 to 3 %, far below the threshold. This
rule is fixed: it does not depend on the level and cannot be edited in the Advanced view.

## The session file `fits_organizer_session.json`

Everything the app knows about a target is in **`fits_organizer_session.json`, inside its Root Folder**, and nowhere
else. The target folder carries its own analysis with it, and the app is portable.

- **If you delete the JSON, the app knows nothing about that folder**: when you reopen it, every frame shows up
  unanalyzed, without marks and with the default settings, **even if `organized/`, `all/` or `rejected/` exist**. The
  app does not infer a frame's status from the subfolder it is in.
- If the JSON and the subfolder disagree (for example, you moved an Accepted frame to `rejected/` by hand), **the JSON
  wins**: the status bar warns you and ORGANIZE FILES puts the frame back where it belongs.
- It is saved automatically (after analyzing, marking, changing a setting, moving and on close), atomically. Opening a
  folder without a JSON does not create one. If the file is damaged, you are warned and it is kept under a new name
  (`fits_organizer_session.corrupt-<date>.json`).
- Frames are recognized even if you move or rename them: by name + size + date and, failing that, by a quick hash of
  the first and last MB.
- FITS files are **never** modified.

Format (summarized):

```jsonc
{
  "format": "fits-organizer-session",
  "schema": 2,
  "algo_version": 3,                 // version of the measuring algorithm
  "app": "…", "saved_at": "…", "note": "…",
  "session": {
    "rejection": {                   // level and thresholds of the rejection panel
      "level": 2,                    // 0 = Very permissive … 4 = Very strict
      "custom": false,               // true if thresholds were edited in Advanced
      "overrides": { "Ha": { "ecc_max": 0.6 } },
      "manual": { "focal_mm": null, "pixel_um": null, "aperture_mm": null,
                  "seeing_arcsec": null, "guide_rms_arcsec": null },
      "pierside_ecc": false
    },
    "filter_profile": {              // "Use filter profile" checkbox and confirmed filters
      "enabled": false,
      "assignments": { "OXYGENIII": { "id": "nb_oiii", "raw": "Oxygen III" } }
    },
    "optics": {                      // "corrector or reducer?" answers per optical train
      "trains": { "<focal>|<camera>|<telescope>": { "corrector": true, "label": "…" } },
      "central_pct": 50
    },
    "layout": "organized"            // "none" | "organized" | "all"
  },
  "ignore_overrides": {              // decisions from the "Ignored files" dialog
    "stacked/M42_L.fits": { "action": "frame", "name": "M42_L.fits", "size": 483840, "at": "…" }
  },
  "frames": [                        // one entry per frame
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

`state.useful` is the status (**true** = Accepted, **false** = Rejected), `state.manual` marks a ✋ manual mark and
`state.reasons` holds the rejection reasons (as language-neutral codes). The example values are illustrative.

**Migration**: versions before 2026-12-08 used `fits_analysis.json`. When you open a folder with that file, it is
renamed to `fits_organizer_session.json` and its metrics and statuses are recovered; nothing is deleted.

In its own folder the app only stores `fits_organizer_settings.json`, with the base folder, the last folder reviewed and
the interface language. Nothing about targets.

## Files the app ignores

The app only works with **capture frames**. Everything else stays where it is and is never analyzed, shown, moved or
sent to the Trash:

- **Non-FITS files** (`.py`, `.txt`, `.xisf`, `.csv`…). Exception: JPG/PNG previews with the same name as a frame,
  which ORGANIZE FILES moves to `previews/`.
- **Stacked FITS** (Astro Pixel Processor, PixInsight / WBPP, Siril, DeepSkyStacker, Sequator…), **processed
  intermediates** (`pp_`, `r_pp_`), **calibration masters** and FITS files without an image.

A FITS file counts as stacked when it adds up to **3 points or more with at least one strong signal** from the header
(number of combined frames, integration keywords, HISTORY, processing software, total EXPTIME…). A normal frame scores
0. The **🚫 Ignored: N** button in the status bar shows the list with the reason for each file, and there you can force
**Treat as frame** or **Ignore** per file.

## Technical notes

- OSC: *superpixel* debayer (2×2 → 1 RGB pixel, half resolution), fast and artifact-free. It honors
  `XBAYROFF`/`YBAYROFF`. The analysis uses the 2×2 luminance and reports FWHM in sensor pixels.
- FWHM = 2 × HFR (half-flux radius), exact for a Gaussian profile.
- PixInsight-style STF: median and MAD over a subsample, shadow clipping at −2.8 MAD, target background 0.25, per
  channel in color. Images larger than 3000 px are downscaled for display, and the next frames are preloaded.
- Unreadable FITS files are marked as Rejected and go to `rejected/` (they are never deleted automatically).
- The list takes 2/5 of the width and the viewer 3/5 (*View → Reset proportion*).

## Code structure

All the code is in the `fits_organizer/` package (started with `python -m fits_organizer`); the folders at the end of
the table are at the top level. The core does not depend on Qt; the interface is in `main.py` and the dialogs. Source
code comments are in Spanish.

| File | Contents |
|---|---|
| `library.py` / `library_window.py` | Library (main screen): scan of the base folder, tree and buttons |
| `library_ops.py` | Organize and Trash on the selected targets (no Qt) |
| `main.py` | Review window, dark theme, frame table, per-filter summary, Blink viewer |
| `i18n.py` | Interface language: `tr(es, en)`, plurals, system language |
| `fits_processor.py` | FITS reading, filter / OSC, debayer, STF |
| `batch_analyzer.py` | Per-frame metrics with `sep` (also coma by zones and double stars) |
| `rejection.py` | Levels, per-filter thresholds, robust statistics and rejection reasons |
| `rejection_panel.py` | Rejection panel (Simple / Advanced / Equipment data) |
| `equipment.py` | Filter and camera tables, equipment profile (scale, expected FWHM, gain) |
| `field_check.py` · `optics_dialog.py` | Coma, curvature, tilt and vignetting; the "corrector?" question |
| `filter_names.py` · `filter_match.py` · `filter_dialog.py` | Unified name of each filter, recognition and dialogs |
| `importer.py` · `import_dialog.py` | Import from ASIAIR / Stellavita USB drives or folders (core without Qt, and dialog) |
| `import_log.py` | Record of each import and how to undo it |
| `file_organizer.py` | `organized/`, `all/`, `rejected/`, `previews/`, moves and Trash |
| `analysis_cache.py` | Per-folder session JSON (save, restore, migrate) |
| `stack_detect.py` · `ignored_dialog.py` | Detection of stacks, masters and non-FITS files, and its dialog |
| `workers.py` | Threads, multiprocess analysis and Blink preloading |
| `data/` | `filters.json`, `cameras.json` and their documentation (`README_data.md`) |
| `assets/` | App icon (`.ico` for Windows, `.png` window icon on macOS/Linux, `.icns` for the Desktop `.app`) |
| `packaging/` | PyInstaller spec, entry point and `build_windows.bat` for the Windows executable |
| `tools/` | Auxiliary scripts: `make_icns.py` (regenerates the `.icns`), `scan_doubles.py` (read-only diagnostics) |
| `tests/` | Tests and minimal data from real sessions (metrics only, no images) |

## Tests

```bash
python tests/test_rejection_json.py .     # rejection engine with real metrics, no Qt or FITS
python tests/test_i18n.py .               # no untranslated Spanish text; reasons in both languages
python tests/test_import.py .             # import core with synthetic ASIAIR / Stellavita folders, no Qt
python tests/test_import_undo.py .        # import record and undo (copy and move), no Qt
```

The other tests in `tests/` use Qt in offscreen mode (`QT_QPA_PLATFORM=offscreen`) and synthetic FITS files.

**Developers:** adding `"test_mode": true` to `fits_organizer_settings.json` shows an *Undo import* button that reverts
the last import (using its record), to test the import flow again and again.

## License

Copyright (c) 2026 Vandrac.

Fits Organizer is distributed under the **[PolyForm Noncommercial 1.0.0](LICENSE)** license. You may use, study,
modify and share it **for any noncommercial purpose**: personal use, hobby, research, education or nonprofit
organizations. **Commercial use is not allowed** (selling it, including it in a paid product or service, etc.) without
separate permission from the author. If you redistribute it, include the `LICENSE` file with its `Required Notice`
line.

Note that, because of that restriction, this license is **not "open source" under the OSI definition**: the code is
visible and can be modified, but not for commercial purposes.
