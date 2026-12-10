# Third-party libraries / Bibliotecas de terceros

Astro Library is licensed under PolyForm Noncommercial 1.0.0 (see `LICENSE`). That license covers Astro Library's own
code only. The libraries below keep their own licenses, which also apply to the copies shipped with the Windows `.zip`.

Astro Library usa la licencia PolyForm Noncommercial 1.0.0 (ver `LICENSE`), que solo cubre su propio código. Estas
bibliotecas conservan sus licencias, también en las copias que van dentro del `.zip` de Windows.

| Library | Version* | License | Copyright | Text | Source |
|---|---|---|---|---|---|
| Qt for Python (PySide6, shiboken6) and Qt | 6.12.1 | LGPL v3 | The Qt Company Ltd. and other contributors | `LGPL-3.0.txt`, `GPL-3.0.txt` | https://code.qt.io/cgit/pyside/pyside-setup.git/ · https://download.qt.io/official_releases/qt/ · third-party code in Qt: https://doc.qt.io/qt-6/licenses-used-in-qt.html |
| sep | 1.4.1 | LGPL v3 or later (parts BSD / MIT) | Emmanuel Bertin, Kyle Barbary and others | `sep.txt`, `LGPL-3.0.txt`, `GPL-3.0.txt` | https://github.com/sep-developers/sep |
| NumPy | 2.5.5 | BSD-3-Clause (and others) | NumPy Developers | `numpy.txt` | https://github.com/numpy/numpy |
| Astropy | 8.0.3 | BSD-3-Clause | Astropy Developers | `astropy.txt`, `astropy-iers-data.txt` | https://github.com/astropy/astropy |
| PyERFA | 2.0.1.5 | BSD-3-Clause | The PyERFA Developers | `pyerfa.txt` | https://github.com/liberfa/pyerfa |
| pyqtgraph | 0.14.0 | MIT | University of North Carolina at Chapel Hill and others | `pyqtgraph.txt` | https://github.com/pyqtgraph/pyqtgraph |
| Send2Trash | 2.2.0 | BSD-3-Clause | Virgil Dupras, Andrew Senetar | `Send2Trash.txt` | https://github.com/arsenetar/send2trash |
| pywin32 (Windows) | 312 | PSF and BSD-style | Mark Hammond and others | `pywin32.txt` | https://github.com/mhammond/pywin32 |
| Python | 3.10-3.13 | PSF License | Python Software Foundation | `Python.txt` | https://www.python.org |

\* Versions used to prepare these notices; a release build may include newer ones.

## LGPL libraries / Bibliotecas LGPL

PySide6, Qt and sep are used unmodified and are shipped as separate files in the `_internal` folder, so you can replace
them with your own build of the same library. The license of Astro Library does not restrict what the LGPL allows you to
do with them, including reverse engineering to debug such changes.

PySide6, Qt y sep se usan sin modificar y van como archivos separados en la carpeta `_internal`: puedes sustituirlos
por tu propia compilación de la misma biblioteca. La licencia de Astro Library no limita lo que la LGPL te permite hacer
con ellas, incluida la ingeniería inversa para depurar esos cambios.
