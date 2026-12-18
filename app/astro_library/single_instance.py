"""
single_instance.py
==================

Una sola instancia de la app por usuario. La primera toma un candado (``QLockFile`` en ``USER_DIR``, que se
libera solo si el proceso muere) y escucha en un ``QLocalServer``; una segunda instancia no abre otra ventana:
avisa a la primera por ese socket (que se trae al frente) y sale.

Uso (``main.main``, tras crear ``QApplication`` y antes del splash)::

    guard = SingleInstance(USER_DIR)
    if not guard.acquire():
        return 0                      # ya hay una abierta: se le ha pedido que se muestre
    guard.on_activate = lambda: bring_to_front()
"""

from __future__ import annotations

import getpass
import hashlib
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QLockFile, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

MESSAGE = b"activate\n"
CONNECT_MS = 500


def _server_name(key: str) -> str:
    """Nombre del socket local: distinto por usuario del sistema y por carpeta de la app."""
    digest = hashlib.sha1(f"{getpass.getuser()}|{key}".encode("utf-8", "replace")).hexdigest()[:12]
    return f"AstroLibrary-{digest}"


class SingleInstance(QObject):
    def __init__(self, user_dir: Path, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        user_dir = Path(user_dir)
        user_dir.mkdir(parents=True, exist_ok=True)
        self._name = _server_name(str(user_dir.resolve()))
        self._lock = QLockFile(str(user_dir / "astro_library.lock"))
        self._lock.setStaleLockTime(0)         # solo «vieja» si el proceso que lo tiene ya no existe
        self._server: Optional[QLocalServer] = None
        self.on_activate: Optional[Callable[[], None]] = None

    def acquire(self) -> bool:
        """True = somos la instancia principal. False = ya había otra (se le avisa) y hay que salir."""
        if self._lock.tryLock(0):
            self._listen()
            return True
        if self._notify_existing():
            return False
        # Candado ocupado pero sin nadie escuchando: la otra instancia está arrancando (o se está cerrando).
        # Se reintenta un instante; si sigue sin responder, se sale igualmente para no abrir una segunda ventana.
        for _ in range(10):
            if self._lock.tryLock(100):
                self._listen()
                return True
            if self._notify_existing():
                return False
        return False

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()

    # -- interno -------------------------------------------------------------------------------------------

    def _listen(self) -> None:
        QLocalServer.removeServer(self._name)         # resto de una ejecución anterior que murió
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.UserAccessOption)
        if server.listen(self._name):
            server.newConnection.connect(self._on_connection)
            self._server = server

    def _notify_existing(self) -> bool:
        sock = QLocalSocket()
        sock.connectToServer(self._name)
        if not sock.waitForConnected(CONNECT_MS):
            return False
        sock.write(MESSAGE)
        sock.waitForBytesWritten(CONNECT_MS)
        sock.disconnectFromServer()
        return True

    def _on_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            conn.disconnected.connect(conn.deleteLater)
            conn.waitForReadyRead(100)
            conn.disconnectFromServer()
            if self.on_activate is not None:
                self.on_activate()
