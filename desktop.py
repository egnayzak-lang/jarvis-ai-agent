"""Optional Windows desktop shell.

Starts the same FastAPI app on a free loopback port and shows it in a native
window. Install the desktop extras first (``pip install -r requirements-desktop.txt``);
without PySide6 the web version (``run_web.bat``) works the same.

Known limit: Qt WebEngine does not support the Web Speech API on every build, so
speech recognition is more reliable in Chrome or Edge via ``run_web.bat``.
"""

from __future__ import annotations

import socket
import sys
import threading

import uvicorn

from server import app

TITLE = 'JARVIS AI | Developed by Omar Waled'


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def main() -> int:
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication, QMainWindow
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        print('PySide6 is not installed. Run: pip install -r requirements-desktop.txt')
        print('Or start the web version instead: python -m uvicorn server:app --host 127.0.0.1 --port 8000')
        return 1

    port = free_port()
    config = uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning')
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()

    qt = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle(TITLE)
    win.resize(1200, 800)
    view = QWebEngineView()
    win.setCentralWidget(view)
    view.load(QUrl('http://127.0.0.1:%d/' % port))
    win.show()
    try:
        return int(qt.exec())
    finally:
        server.should_exit = True


if __name__ == '__main__':
    raise SystemExit(main())
