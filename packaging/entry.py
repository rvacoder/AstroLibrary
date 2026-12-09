"""Punto de entrada del ejecutable (PyInstaller). Desde el código se sigue usando ``python -m fits_organizer``."""
import multiprocessing
import sys

if __name__ == "__main__":
    # Antes de importar nada pesado: los procesos hijos del análisis en lote (spawn) se reconocen aquí
    # y salen sin abrir otra ventana.
    multiprocessing.freeze_support()
    from fits_organizer.main import main
    sys.exit(main())
