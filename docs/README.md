<p align="center">
  <b>English</b> | <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img src="../app/assets/astro_library.png" alt="Astro Library icon" width="128">
</p>

<h1 align="center">Astro Library</h1>

<p align="center">
  Review, score and organize your astrophotography FITS frames before stacking.<br>
  Blink viewer · batch quality analysis · level-based rejection · organization by filter
</p>

<p align="center">
  <a href="../app/LICENSE"><img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-orange"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-tested-success">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-tested-success">
</p>

---

**Astro Library** is a desktop application for **Windows and macOS**, written in Python + Qt (PySide6), for the most
tedious part of an astrophotography session: looking through hundreds of *lights*, removing the bad ones and leaving
the rest ready to stack. It works with **mono** cameras (LRGB, SHO) and **color / OSC** cameras, and it is designed for
the folders created by ASIAIR, NINA, StellaVita and similar tools.

The app measures every frame (FWHM, eccentricity, SNR, background, stars…), suggests which frames to reject based on
your equipment and on the statistics of the session itself, lets you review them in a **Blink**-style viewer and, when
you decide, moves them to `light/<FILTER>/` or to `rejected/`. **It never deletes or overwrites anything**:
rejected frames can go to the system Trash, where they can be recovered.

> The interface is available in **English and Spanish** (File → Settings → Appearance). **ORGANIZE FILES**
> is named the same in both languages.
> *Este README también está en [español](README.es.md).*

## Contents

- [Language](#language)
- [Screenshots](#screenshots)
- [Features](#features)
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

The app is available in **English** and **Spanish**. Pick the language in **File → Settings → Appearance**
(*English* / *Español*). It switches immediately, without restarting, with the same library. On first launch the app follows the
system language (Spanish if the system is in Spanish, English otherwise) and then remembers your choice in
`astro_library_settings.json`.

Rejection reasons are stored in `fits_organizer_session.json` as language-neutral **codes** (e.g.
`@ecc|v=0.73|lim=0.65`) and are translated when shown, so a folder analyzed in one language reads correctly in the
other. Older JSON files, with the reasons written in Spanish, are converted when opened. The reference notes of the
filter table (`app/data/filters.json`) are only in Spanish.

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

- **Start screen** showing what is being loaded, which opens the app with the library already read, and **About**
  (ⓘ button or Help menu) with the version, the license and the link to [comment on GitHub](https://github.com/rvacoder/AstroLibrary/issues).
- **Damaged files**: a FITS with a broken or half-copied header does not stop the reading; it is reported under the tree
  by name and the app neither moves nor deletes it. If reading takes long, “Open without waiting” opens the app meanwhile.
- **Library** as the main screen: your library sorted by camera, year, session and target, with frames, integration,
  nights and calibration; from it you import and organize.
- **Blink viewer** with Play/Pause, speed from 0.1 to 2 s, zoom and PixInsight-style automatic stretch (STF).
  *Superpixel* debayer for OSC.
- **Compare with best**: a curtain between the selected frame and the best one of its filter, aligned by their stars.
- **Parallel batch analysis** with [`sep`](https://github.com/kbarbary/sep): FWHM, eccentricity, roundness deviation,
  SNR, star count, background, background noise, BG Rate and **double stars** caused by guiding jumps.
- **Rejection panel** with 5 levels (from *Very permissive* to *Very strict*), an Advanced view with per-filter
  thresholds, and limits computed from your equipment (″/px scale, filter, camera, seeing and guiding).
- **Coma, field curvature and tilt detection**: with lenses or telescopes without a corrector, it measures the center
  of the image so that good frames are not rejected because of the corners.
- **Manual marks ✋**: accept or reject any frame by hand; the mark is kept when you reanalyze, change the level or
  organize.
- **The main screen remembers** the window size and position, whether you use it maximized or as a window, and the
  panel widths you set.
- **Object summary** below the file list: accepted and rejected hours, per-filter breakdown, nights, equipment,
  quality, stacks and disk size; with **Copy** and **Export to TXT**.
- **Import** the night's frames from the ASIAIR / Stellavita USB drive (automatic, it opens when you plug it in) or
  any folder (manual) into your library: each frame goes to its camera, session, target and filter; darks and bias to the monthly master calibration;
  safe copy or move and a summary before doing anything.
- **Organization by filter**: analyzing moves the frames to `light/<FILTER>/` or `rejected/`, with unified filter names
  (Blue/B → **B**, Hydrogen-alpha/Ha → **Ha**, Sulphur II/S → **SII**…).
- **Ignores** stacked images, calibration masters, processed intermediates and non-FITS files, so they are never moved
  by mistake. ASIAIR JPG previews are set aside in `previews/`.
- **Portable**: everything the app knows about a target lives in a JSON file inside its own folder. You can move the
  app folder or the data folder to another computer.
- **No internet needed**: the filter (53) and camera (67) tables ship with the app in `data/`.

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
- Dependencies (installed by `run.bat` or `pip`), in [`app/requirements.txt`](../app/requirements.txt): PySide6, pyqtgraph, numpy,
  astropy, sep and Send2Trash (plus pywin32 on Windows).

## Installation

The root of the download holds only four files; everything else is inside `app/` and `docs/`:

| File | What it does |
|---|---|
| `run.bat` | Opens the app on Windows |
| `run.command` | Opens the app on macOS |
| `create_desktop_shortcut.bat` | Puts an "Astro Library" icon on the Windows Desktop |
| `create_desktop_shortcut.command` | Puts "Astro Library.app" on the Mac Desktop |

There is no `.exe` to download: the app runs from its source code with the Python installed on your computer.

### Windows: `run.bat`

1. On the GitHub page press **Code → Download ZIP** and **extract the whole ZIP** (right-click → *Extract All…*)
   wherever you like. Do not run the files from inside the ZIP. You can also clone it:
   ```bash
   git clone <repository-url> AstroLibrary
   ```
2. Install Python 3.10+ if you don't have it (see [Requirements](#requirements)).
3. **Double-click `run.bat`**. If Windows warns that the file comes from the internet, choose **More info → Run
   anyway** (it is a text file: you can open it in Notepad and read what it does).
   - **The first time** it looks for Python (it prefers 3.12, 3.13, 3.11 and 3.10 through `py`, and otherwise
     `python`), creates the `app\.venv\` environment and installs the dependencies there, with the pip cache in
     `app\.cache\pip\`. It takes a few minutes and shows the progress in a console.
   - **Later launches** check that the environment works and open the app directly, without a console.
   - If the dependencies change, it installs only what is needed. If `.venv` is broken (for example, you copied the
     folder to another computer), it deletes it and creates it again.
4. Optional: **double-click `create_desktop_shortcut.bat`** to create an "Astro Library" shortcut on the Desktop, with
   its icon. From there you can pin it to Start or to the taskbar. If you move the app folder, run it again.

`run.bat` variants:

```bat
run.bat                      :: opens the app
run.bat "D:\Sessions\M42"    :: opens the app with that folder
run.bat --console            :: opens with a console to see errors (if the app does not show up)
run.bat --reinstall          :: deletes .venv and reinstalls everything
```

`run.bat` uses paths relative to itself, so you can move or copy the folder. To take it to another computer, copy it
without `app\.venv` and `app\.cache` (they weigh hundreds of MB) and it will reinstall itself on first launch.

**Your data** (preferences `astro_library_settings.json`, custom filters `app/data/user_filters.json`, catalog backups) is
saved inside `app/`. To update, extract the new version over the old folder. If you come from a version that saved them
in the root folder, they are copied into `app/` on first launch and the old ones are not deleted; run the shortcut
script again, because the icon moved. Settings saved when the app was called Fits Organizer
(`fits_organizer_settings.json`) are copied too.

### macOS: `run.command`

1. Download the repository (**Code → Download ZIP**) and unzip it wherever you like (for example, in Documents), or
   clone it with `git clone <repository-url> AstroLibrary`.
2. Install Python 3.10–3.13 if you don't have it (see [Requirements](#requirements)). `run.command` looks for
   `python3.12`, `python3.13`, `python3.11` and `python3.10` in the PATH, in `/Library/Frameworks/Python.framework`
   (python.org) and in Homebrew (`/opt/homebrew`, `/usr/local`). It does not use Apple's `python3` (it is 3.9).
3. **Double-click `run.command`**. Terminal opens:
   - **The first time** it creates the `app/.venv/` environment and installs the dependencies there, with the pip cache
     in `app/.cache/pip/`. It takes a few minutes.
   - **Later launches** open the app directly, and you can close the Terminal window (the app stays open). Like
     `run.bat`, it only reinstalls if the dependencies change, a package is missing or `.venv` is broken.
   - It removes the internet quarantine flag (`com.apple.quarantine`) from the app folder, so macOS does not ask again
     about the other files.
4. Optional: **double-click `create_desktop_shortcut.command`** to create **"Astro Library.app"** on the Desktop, with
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
  chmod +x run.command create_desktop_shortcut.command
  ```
  (or, without changing permissions, `bash run.command`).

`run.command` variants (from Terminal, in the app folder):

```bash
./run.command                       # opens the app
./run.command "/Volumes/Data/M42"   # opens the app with that folder
./run.command --console             # keeps the app in the foreground to see errors
./run.command --reinstall           # deletes .venv and reinstalls everything
```

When the app is opened without `--console`, its log goes to `app/.cache/astro_library.log`. On the Mac, the `Ctrl` of
the shortcuts is `⌘`, and **Quit** is in the app menu (`⌘Q`).

### Manual (Windows, macOS or Linux)

```bash
cd app
python -m venv .venv            # on macOS: python3.12 -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS:    source .venv/bin/activate
pip install -r requirements.txt
python -m astro_library       # or: python -m astro_library "/path/to/session"
```

## User guide

The app opens in the **Library**, the main screen. It works with a **library**: a folder that the app lays out like this:

```
MyLibrary/
├── _catalog/
│   ├── library.db                          ← catalog (SQLite)
│   └── backups/                            ← automatic copies of the catalog
└── ASI2600MC/                              ← one folder per camera
    ├── 00_MASTER_CALIBRATION/
    │   └── 2026-12/
    │       ├── Bias/
    │       └── Darks/
    └── 2026/
        └── Session_1202_Scope/             ← month and day of the first night + the name you choose
            ├── Flats/
            ├── DarkFlats/                  ← optional
            └── NGC5139/
                ├── fits_organizer_session.json   ← what the app knows about this target
                ├── light/<FILTER>/               ← accepted frames by filter
                ├── all/                          ← only while prepared for stacking
                ├── rejected/
                ├── stacked/                      ← your masters (.fits / .xisf)
                └── processed/                    ← your TIFF / JPG / PNG
```

- The **camera** comes from `INSTRUME` (plus `BAYERPAT` to tell color from mono).
- A **session** is one set of flats: the same camera and telescope / lens, even over several nights. When you take new
  flats, start another session. Its name is `Session_` + month and day of the first night (`MMDD`) + whatever you type
  (by default the telescope, shortened: `William Optics – RedCat 51` → `WORedCat51`; no spaces or accents). The year is the folder's (the first night's, even if the session runs
  into January), so the same name can appear in different years. Sessions from earlier versions, with the year in the
  name, keep working: when it opens the library the app offers to remove it, showing the list and asking first (also in
  **Settings → Maintenance**); if two would end up the same, the second one gets `-2`. If you mount a reducer, create it
  as another telescope / lens (for example `Askar – 103APO 0.8x`).
- The **night** is the date of (local time − 12 h).
- `library.db` holds the library index and your equipment. The index is rebuilt by rescanning; equipment names are not,
  so it is backed up (see below). The status of each frame lives in the `fits_organizer_session.json` of its target. If
  you come from an earlier version, the `library.db` in the root is moved to `_catalog/` automatically.
- **Everything the app writes to disk is named in English**, whatever the interface language. When it opens a library
  made with an earlier version it renames the Spanish folders (`_catalogo` → `_catalog`, `_Importaciones` →
  `_imports`, `_Calibracion` → `_Calibration`, `00_CALIBRACION_MAESTRA` → `00_MASTER_CALIBRATION`) without
  overwriting or deleting any file.
- **After an import** only the targets and sessions that received files are read, and the tree stays on screen
  meanwhile. **Refresh** (F5) checks in the background what changed on disk and reads only what is new or modified; **Verify library** (Ctrl+Shift+F5) rereads every frame, also without emptying the tree.
- **Catalog backups**: after importing, organizing or deleting, and when the app closes, if the catalog changed and at
  least an hour passed since the last copy. They go to `_catalog/backups/` and to `app/backups/<library name>/`
  in the app folder: the 10 most recent plus the last one of each of the last 7 days. If the library drive is not connected, nothing
  happens.
- **Recovery**: if `library.db` is missing or does not open, the app warns you and restores the most recent copy that
  does; if there is none, it is rebuilt by rescanning. **File → Restore from backup…** lets you pick a copy by hand.
- Folders organized with earlier versions (`<target>/organized/`, `_Calibration/`) are still shown; their frames are
  not reorganized automatically.

### The Library

![Library](screenshots/en/library.png)

- **File → Select library…** (or Settings → Library) chooses the root folder of the library. The app remembers it and opens it on the next start.
- The window has three panels:
  - **Folder tree** (left): camera → year → session → target → filter (when a target has a single filter its
    folder is not shown: select the target to see its files). Folders you create yourself are shown too; those
    inside a filter folder count as frames of that filter. Each session has a **Flats** folder when it holds files; it is
    listed before the targets, as is a processed folder (`processed` / `Procesados`) kept in the session. **Flats**
    (light blue), **stacked** (violet blue), **processed** (light purple) and **rejected** (red) have their own colors;
    the last three are shown in bold italics, and the files inside processed use its color. Inside a target the order is
    processed, stacked, the filters (alphabetically, with any other folders) and rejected last. **Expand all** and
    **Collapse all** are above the tree, with a box to **search objects** (`Ctrl+F` / `⌘F`): the tree keeps the targets
    whose name contains what you type, ignoring case and spaces (`M41` = `M 41`).
  - **Files** (center): what is inside the selected folder and its subfolders, with filter, exposure, size, resolution
    and date (the status is in the tooltip). It fills when you select a **target or something inside it** (also `Flats` or
    a last-level calibration folder); on a camera, a year or a session it stays empty, so that thousands of files are not
    loaded. Above it you see how many are listed. The name of a rejected frame is shown in red. Files are listed in a
    fixed order: processed, stacked, lights and rejected, by name inside each group. The **File** header does not sort;
    the other headers sort inside each group.
  - **Object summary** (center, below): totals of the whole target, with **Copy** and **Export to TXT**.
  - Clicking a folder with files selects the first one in the list, so it shows right away.
  - **Preview** (right, collapsible with **Preview**): the selected FITS (auto-stretched), JPG or PNG. It takes the
    spare width.
- **Flats, darks, bias and dark flats** can be browsed and previewed, but they are never organized or analyzed.
- **Damaged FITS**: if a file cannot be read, a notice appears below the tree. Click it and the app goes to that file
  and selects it in the list (with several, each click moves to the next one). It shows a warning icon, “Damaged” and the
  reason on hover; the preview explains it and you can move it to the Trash with `Del` or right-click.
- **Delete like in a file explorer**: `Del` (`⌫` or `⌘⌫` on macOS) or right-click sends the selected files or folders to
  the **system Trash**, never permanently, always after a confirmation. If the drive has no Trash (network or removable
  drive, Recycle Bin turned off or too small), nothing is deleted. The session file of the target is updated; a file you
  recover from the Trash comes back as not analyzed.
- **Right-click → Open location**: a folder opens showing its contents; a file is shown selected in Explorer / Finder
  (on Linux its folder opens).
- **Right-click on frames → Accept manually / Reject manually / Remove manual mark** (back to the automatic criterion),
  **Copy name** and **Copy full path**, as in the Analyzer. The frame is moved at once, as in the Analyzer: rejected to
  `rejected/`, accepted to `light/<FILTER>/` (nothing is overwritten: a repeated name gets a number). The mark is saved
  in the session file of the target.
- While the Analyzer is open, the Library updates the target being analyzed (for example, `rejected/` appears).
- **File → Settings** (`Ctrl+,` / `⌘,`, or the ⚙ button at the top right): library, catalog backups, import defaults and warning margins, equipment
  (telescopes and reducers), default rejection level, appearance (language and color themes: blue, forest or ocean,
  with your own colors for the interface and the folders; *rejected* is always red), deletion and maintenance
  (rescan, clear the reading cache, open the error log).
- **Drag and drop from Explorer / Finder** onto a session (or any folder inside it) imports the files or folders into
  that session. A confirmation always appears: you choose **copy or move** (it starts with your default) and see the
  destination session, the target detected in each file (each frame goes to that target, not to the folder you drop it
  on), camera, filter, nights and warnings. A different camera cannot be confirmed.
- **Dropping anywhere else on the tree panel** (a camera, a year, empty space, the search box or the buttons) opens
  Import and reads what you dropped, exactly like the drop area of its Manual mode: targets are detected in the files
  and the session is chosen or created in the last step. Nothing can be dropped onto a target that is in `all/`.
- **Right-click → Import into this session…**: on a session or any folder inside it (target, filter, Flats…). It is the
  same Import, but everything goes to that session, without asking for telescope / lens or session (darks and bias still go to
  the camera calibration). Frames from another camera are blocked; a different focal length or distant nights only warn.
- **Target alias** (right-click a target → **Rename (alias)…**, or `F2`): renames its folder, in every session that has
  it, after a confirmation (`IC1805` → `Heart`). The alias is remembered: new frames of that target go to the aliased
  folder, and you can search by alias or ID. To go back, type the ID. The same name can be used in
  different sessions; nothing is renamed only if the name is not valid or that folder already exists in the session.
  On Windows it also works while Explorer is looking inside the folder; if a program has one of its files open, the
  app says which one.
- **Object names** (Settings → Library, on by default): a catalog target gets its name in its folder, in the chosen
  language: `M33 [Triangulum Galaxy]` / `M33 [Galaxia del Triángulo]`. New folders get it when importing; on **Refresh**
  (`F5`) or **Verify library** the app lists the folders still called just `M33` (or named in the other language) and
  renames them after a confirmation. Names you typed yourself are never touched. The catalog (344 targets: all Messier
  and Caldwell, plus popular NGC, IC, Sharpless, Barnard…) comes from Astro Gallery and is built in.
- On **processed** folders, the number in the tree is how many files they hold.
- **🔍 Analyze Lights** opens the **Analyzer** for **one** target (a double-click in the tree only expands or collapses
  the folder; also in the target's right-click menu): Blink viewer and analysis. It opens at 80 % of the main window, which stays locked until you close it. `F5` checks the library for changes.
- **Organizing works from the selected folder down**: a camera or session covers all its targets (`Ctrl`/`⌘` or
  `Shift` + click selects several).
- Reading the library moves no frames (it only updates `library.db`).

### 0. Import new frames
**📥 Import** (Ctrl+I) brings frames from the ASIAIR / Stellavita USB drive, or from any folder, into the selected
library.

- Choosing the files asks nothing about sessions: target, camera, filter and night come from each file.
- The screen reminds you how to import cleanly: in batches (one night or session at a time), without mixing cameras, and
  checking the summary.

- **Automatic**: the app lists only **external drives** (USB, SD card, FireWire; on macOS also anything the system
  reports as not internal). Internal disks, network drives and disk images are never searched. It recognizes by content
  an **ASIAIR** or a **Stellavita**; any other external drive with FITS files is listed too. The kind comes from
  `IMAGETYP` (or the name) and the target from the folder, the sequence or the file name; `IC342`, `IC_342` and `IC 342`
  are the same. Lights with no object are imported if you type the name (double-click the row).
- **When you plug in a USB drive** (or a card, or an external disk) with FITS frames, the running app detects it and
  opens Import with that drive selected; nothing is imported by itself. Drives already connected when the app started and
  the library's drive do not count, and if the app is busy it waits until it is free. Turn it off in **Settings → Import**.
- **Manual**: drop folders or FITS files on the big area, or click it to choose a folder (it opens in the last one you
  chose).
- **While the files are being read** both modes are disabled and the progress is shown in bold; to switch source,
  press **Cancel**.
- **N.I.N.A.**: its headers are read (the target comes from `OBJECT`), as are its folder templates
  (`<target>/<date>/LIGHT/<filter>/`) and, when the header lacks them, the type, filter, exposure, gain and temperature
  in the file name.
- **Camera column** in the list of what will be imported. When the checked files come from more than one camera (each
  one gets its own session), the cells are highlighted and a notice says so; hover one to see the header's `INSTRUME`
  and `BAYERPAT`, which the camera comes from.
- **Stacks and processed images** (Manual mode): stacked FITS go to `<target>/stacked/`; calibrated or registered FITS
  and images (`.png`, `.tif`, `.tiff`, `.jpg`, `.jpeg`) go to `<target>/processed/`. They are not analyzed and do not
  count as frames. They go to the session of their target's lights (the one in this import, or the most recent one that
  has it); if none has it, they are not imported and you are told. Frame previews (the small ASIAIR JPG) are not imported, and Automatic mode does not read images.
- Frames are FITS files (`.fits`, `.fit`, `.fts`). PixInsight `.xisf` files are not supported: you get a warning
  and they are left where they are.
- **Last step — the session**, one per camera. At the top, one line with what will be imported (**Show details** unfolds
  the per-target table and the destination folders). Below, for each camera:
  - the **3 most recent sessions** of that camera and year, as `CAMERA - YEAR - Session_…`, and **Show all** for the
    rest. If what you import starts in January, the session that began in December is offered too;
  - **Create a new session**: only here you choose the telescope / lens (proposed from `FOCALLEN`; if it is not there,
    create it: a single field searches the catalog as **Brand – Model** or accepts another name) and, if you want, the
    end of the name `Session_MMDD_…` (the shortened telescope name by default; checked to be free for that camera and year).
  If there are sessions for that year nothing is preselected and you cannot import until you choose; if there are none,
  **Create a new session** opens straight away. Warnings (focal lengths, nights, missing flats, MOVE) appear below.
- **Where it goes**: lights to `<session>/<Target>/light/<FILTER>/`; flats and dark flats to the session; darks and bias to
  `00_MASTER_CALIBRATION/<YYYY-MM>/`.
- **COPY FILES / MOVE FILES**, with *Remember my choice* (saved as soon as you tick it, even if you cancel). On the same drive, MOVE is instant (nothing is copied); from another drive it copies, verifies and only then deletes from the source.
  Nothing is ever overwritten: a frame already in the library is skipped; if the name matches but the content differs, it
  gets a `_1` suffix.
  When MOVING, before a frame that was already in the library is deleted from the source, both copies are compared byte
  by byte: with many repeated files this takes a few minutes (the summary says so, progress is shown and you can cancel).
- **Continue** shows an analysis screen with its progress (reading the library, comparing the files); you can cancel it.
- A **summary** is always shown before doing anything, and the import is blocked if there is not enough space. It can be
  cancelled without leaving partial files.
- Importing does not analyze or ask what to analyze: do it afterwards, one target at a time, with **Analyze Lights**.
- When it finishes it asks whether you want to **see what was imported**: on **Yes** the targets of the session that got
  files are selected in the tree and their frames are listed (with several sessions, the most recent one).

![Import: choose what to import](screenshots/en/import_select.png)
![Import: summary](screenshots/en/import_summary.png)

### 1. Analyze Lights
Select a target and press **🔍 Analyze Lights** to open the Analyzer. The headers of every frame are read: `FILTER`, `BAYERPAT`, `EXPTIME`,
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
| `F5` | Check the library for changes (quick) |
| `Ctrl+Shift+F5` | Verify library: reread every frame |
| `Ctrl+W` (`⌘W`) | Back to the Library |

Right-clicking the list also offers "Show in Explorer/Finder", "Copy name" and "Copy full path".

**Compare with best** (button above the list, or right click) puts the selected frame next to **the best one of its
filter**: the accepted frame with the highest score. The score compares each metric with the median of the accepted
frames of that filter (FWHM 35 %, SNR 25 %, eccentricity 20 %, stars 10 %, background 10 %); 100 is a typical frame and
no status changes.

- It is a **curtain**: the best on the left, the selected one on the right. Zoom and pan are shared.
- Both are **aligned by their stars** (rotation, scale, shift and mirroring; 12 matching stars are needed). If that is
  not possible, they are shown unaligned, with a warning.
- While they are read and aligned you see **Aligning…**; you can close the window without waiting.
- **Each image has its own buttons** to rotate 90° / 180° and mirror. If turning one breaks the alignment, **Realign**
  overlays them again and **Reset** removes every turn. It is only for viewing: the files are not modified.

### 4. Organize

**Analyzing a target places its frames automatically**: accepted ones in `light/<FILTER>/`, rejected ones in
`rejected/`. If you change marks or the level, they are placed again when you close the Analyzer.

From the Library, on the selected folder and below, with a summary first:

| Button | What it does |
|---|---|
| **ORGANIZE FILES** (in File → Settings → Maintenance) | Sorts without analysis: `light/<FILTER>/` (and `rejected/` if there is analysis or ✋ marks) |
| **PREPARE FOR STACKING** | Moves the accepted frames from `light/<FILTER>/` to `all/`, all together, ready to stack. Only for one target or one of its folders |
| **RESTORE FROM ALL** | Puts the frames in `all/` back where they came from. On a prepared target it is also in the right-click menu (it asks first). While in `all/`, that menu only offers “Open location” and “Restore from ALL”, and the target cannot be deleted, renamed or dropped onto |

Why `all/`: *Astro Pixel Processor*, *DeepSkyStacker* and *Siril* do not scan subfolders when you import from their
interface, so having the Lights in one folder lets you import and stack them without going filter by filter. *PixInsight*
(WeightedBatchPreprocessing) does scan subfolders and does not need it. The same explanation appears in the confirmation.

**Rescan and organize** (right-click a target or any of its folders) is for when you have moved files by hand and the
app no longer counts them properly. It reads the **whole target** again, including `stacked/` and `processed/`, shows how
many files are out of place and, once confirmed, puts them back: frames to `light/<FILTER>/` or `rejected/` by their
status, stacks to `stacked/`, and loose flats, darks and bias frames to the calibration folder of the session or camera.
Nothing is overwritten or deleted. A frame whose `OBJECT` belongs to another target is not moved: you get a warning and
can open its folder.

Frames in a folder of your own (for example `light/Ha/best/`) stay there when organizing.

**Rejected frames to the Trash** is in the Analyzer: choose the **Rejected** view and press
**🗑 Send Rejected to Trash** below the list. It acts on the open target only, asks for confirmation and the files can be
recovered from the system Trash.

- `all/` is temporary: when you review a target its frames go back to their filters, and on startup the app offers to
  restore them. The move is recorded inside the target, so an interrupted one can be undone.
- The JPG/PNG previews of the frames go to `previews/`. An unreadable FITS counts as rejected.
- Loose darks, flats or bias inside a target are not moved (nor analyzed). Nothing is overwritten: if the name exists, `_1`, `_2`… is
  appended.

**Rejection rounds.** Rejections are relative to the set: the limits come from the statistics of each filter, so once
the worst frames are gone the threshold tightens and a new analysis may reject some more. After deleting rejected frames
the app says so and offers **Analyze again**. With **Later**, the target keeps a **Re-analysis recommended** mark (in the
Library tree, its summary and the Analyzer) until you analyze it again; then the result of the round is shown, e.g.
*Round 2: 4 rejected, previously 18*. Repeat until there are very few rejections.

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
another one, create a new one (saved in `app/data/user_filters.json`) or skip it.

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
  unanalyzed, without marks and with the default settings, **even if `light/`, `all/` or `rejected/` exist**. The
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

`state.useful` is the status (**true** = Accepted, **false** = Rejected), `state.manual` marks a ✋ manual mark and
`state.reasons` holds the rejection reasons (as language-neutral codes). The example values are illustrative.

**Migration**: versions before 2026-12-08 used `fits_analysis.json`. When you open a folder with that file, it is
renamed to `fits_organizer_session.json` and its metrics and statuses are recovered; nothing is deleted.

In its own folder (`app/`) the app only stores `astro_library_settings.json`, with the library folder, the last folder reviewed and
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

In the Library file list, stacks, masters and processed files appear in italics and in their own color, with their
type in the **Filter** column, and they don't count as frames.

## Technical notes

- OSC: *superpixel* debayer (2×2 → 1 RGB pixel, half resolution), fast and artifact-free. It honors
  `XBAYROFF`/`YBAYROFF`. The analysis uses the 2×2 luminance and reports FWHM in sensor pixels.
- FWHM = 2 × HFR (half-flux radius), exact for a Gaussian profile.
- PixInsight-style STF: median and MAD over a subsample, shadow clipping at −2.8 MAD, target background 0.25, per
  channel in color. Images larger than 3000 px are downscaled for display, and the next frames are preloaded.
- Unreadable FITS files are marked as Rejected and go to `rejected/` (they are never deleted automatically).
- The list takes 2/5 of the width and the viewer 3/5 (*View → Reset proportion*).

## Code structure

All the code is in the `app/astro_library/` package (started with `python -m astro_library` from `app/`). The core does not depend on Qt; the interface is in `main.py` and the dialogs. Source
code comments are in Spanish.

| File | Contents |
|---|---|
| `library.py` / `library_window.py` | Library (main screen): scan of the library, folder tree, file list and buttons |
| `library_preview.py` | Preview panel of the main screen |
| `structure.py` · `catalog.py` · `sessions.py` | Library paths, `library.db` (equipment and sessions) and grouping of nights into sessions |
| `catalog_backup.py` | Location, backups and recovery of `library.db` (no Qt) |
| `library_ops.py` | Organize the selected folders (no Qt) |
| `repair.py` | Rescan and organize a target with files moved by hand (no Qt) |
| `library_delete.py` · `recycle_bin.py` | Send files and folders to the Trash, never permanently (no Qt) |
| `main.py` | Analyzer window, dark theme, frame table, per-filter summary, Blink viewer |
| `compare_dialog.py` · `star_align.py` · `frame_score.py` | Compare with best: curtain window, star alignment and quality score |
| `i18n.py` | Interface language: `tr(es, en)`, plurals, system language |
| `fits_processor.py` | FITS reading, filter / OSC, debayer, STF |
| `batch_analyzer.py` | Per-frame metrics with `sep` (also coma by zones and double stars) |
| `rejection.py` | Levels, per-filter thresholds, robust statistics and rejection reasons |
| `rejection_panel.py` | Rejection panel (Simple / Advanced / Equipment data) |
| `equipment.py` | Filter and camera tables, equipment profile (scale, expected FWHM, gain) |
| `field_check.py` · `optics_dialog.py` | Coma, curvature, tilt and vignetting; the "corrector?" question |
| `filter_names.py` · `filter_match.py` · `filter_dialog.py` | Unified name of each filter, recognition and dialogs |
| `importer.py` · `import_dialog.py` | Import from ASIAIR / Stellavita USB drives or folders (core without Qt, and dialog) |
| `file_organizer.py` | `light/`, `all/` (with journal), `rejected/`, `previews/`, moves and Trash |
| `analysis_cache.py` | Per-folder session JSON (save, restore, migrate) |
| `stack_detect.py` · `ignored_dialog.py` | Detection of stacks, masters and non-FITS files, and its dialog |
| `workers.py` | Threads, multiprocess analysis and Blink preloading |
| `app/data/` | `filters.json`, `cameras.json`, `telescopes.json` and their documentation (`README_data.md`) |
| `app/assets/` | App icon (`.ico` for Windows, `.png` window icon on macOS/Linux, `.icns` for the Desktop `.app`) |
| `app/tools/` | Auxiliary scripts: `make_icns.py` (regenerates the `.icns`), `scan_doubles.py` (read-only diagnostics) |
| `app/tests/` | Tests and minimal data from real sessions (metrics only, no images) |

## Tests

```bash
cd app
python -m pytest tests/test_libreria.py   # library, sessions, library.db and all/ (needs pytest)
python -m pytest tests/test_catalog_backup.py   # catalog backups, rotation, migration and recovery
python tests/test_session_import.py .     # "Import into this session", single-filter tree and restore (offscreen)
python tests/test_rejection_json.py .     # rejection engine with real metrics, no Qt or FITS
python tests/test_i18n.py .               # no untranslated Spanish text; reasons in both languages
python tests/test_nina.py .               # N.I.N.A. file names, folder templates and headers
python tests/test_search_catalog.py .     # object search, dialog folders, telescope catalog (offscreen)
python tests/test_import_results.py .     # stacks → stacked/, processed images → processed/ (offscreen)
python tests/test_session_rename.py .     # remove the year from session names: backup, undo, dialog (offscreen)
python tests/test_import.py .             # import core with synthetic ASIAIR / Stellavita folders, no Qt
```

The other tests in `tests/` use Qt in offscreen mode (`QT_QPA_PLATFORM=offscreen`) and synthetic FITS files.

## License

Copyright (c) 2026 AstroVandrac.

Astro Library is distributed under the **[PolyForm Noncommercial 1.0.0](../app/LICENSE)** license. You may use, study,
modify and share it **for any noncommercial purpose**: personal use, hobby, research, education or nonprofit
organizations. **Commercial use is not allowed** (selling it, including it in a paid product or service, etc.) without
separate permission from the author. If you redistribute it, include the `app/LICENSE` file with its `Required Notice`
line.

Note that, because of that restriction, this license is **not "open source" under the OSI definition**: the code is
visible and can be modified, but not for commercial purposes.

The app uses third-party libraries under their own licenses: PySide6 / Qt (LGPL v3), `sep` (LGPL v3 or later),
numpy and astropy (BSD), pyqtgraph (MIT), Send2Trash (BSD) and pywin32 (PSF). Their texts and notices are in
[`app/third_party_licenses/`](../app/third_party_licenses/README.md).
