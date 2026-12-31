#!/usr/bin/env python3
"""GHOSTGRID desktop shell: a frameless Qt WebEngine window around the local GHOSTGRID server.

- starts server.py in the background on a free localhost port (and Ollama, if installed and not running)
- custom cyberpunk title bar drawn with Qt widgets (drag, double-click maximise, min / max / close)
- links and reports open in the system browser, downloads go to ~/Downloads
- single instance: launching again just raises the existing window
- remembers window size / position
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QPainter, QPen
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineDownloadRequest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

APP_DIR = Path(__file__).resolve().parent
APP_ID = "ghostgrid"
CYAN, MAGENTA, BG, MUTED = "#00f0ff", "#ff2bd6", "#05080f", "#5d6b7d"
BORDER = 5          # px of invisible resize margin around the window
LOG = Path.home() / ".local" / "state" / "ghostgrid" / "server.log"


def icon_path():
    for p in (APP_DIR / "assets" / "ghostgrid-256.png", Path("/usr/share/icons/hicolor/256x256/apps/ghostgrid.png")):
        if p.exists():
            return str(p)
    return None


def app_icon():
    ic = QIcon()
    for d in (APP_DIR / "assets", Path("/usr/share/icons/hicolor")):
        for s in (16, 32, 48, 64, 128, 256, 512):
            for f in (d / f"ghostgrid-{s}.png", d / f"{s}x{s}" / "apps" / "ghostgrid.png"):
                if f.exists():
                    ic.addFile(str(f), QSize(s, s))
        if not ic.isNull():
            break
    return ic


def free_port(preferred=7077):
    for port in [preferred] + list(range(7078, 7178)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_ollama():
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1)
        return
    except Exception:
        pass
    exe = shutil.which("ollama") or str(Path.home() / ".local" / "bin" / "ollama")
    if Path(exe).exists():
        log = open(Path.home() / ".local" / "state" / "ghostgrid" / "ollama.log", "ab")
        subprocess.Popen([exe, "serve"], stdout=log, stderr=log, start_new_session=True)


# ---------------------------------------------------------------- title bar
class TitleButton(QPushButton):
    def __init__(self, glyph, hover, tip):
        super().__init__(glyph)
        self.setToolTip(tip)
        self.setFixedSize(46, 34)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QPushButton {{ color: {CYAN}; background: transparent; border: none; font-size: 15px; }}
            QPushButton:hover {{ color: #000; background: {hover}; }}""")


class TitleBar(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setFixedHeight(34)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"background: {BG};")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(app_icon().pixmap(20, 20))
        ic.setStyleSheet("background: transparent;")
        lay.addWidget(ic)
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        title = QLabel("GHOSTGRID")
        f = QFont(mono)
        f.setBold(True)
        f.setPointSize(10)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 4)
        title.setFont(f)
        title.setStyleSheet(f"color: {CYAN}; background: transparent;")
        lay.addWidget(title)
        self.status = QLabel("// offline geolocation & osint terminal")
        sf = QFont(mono)
        sf.setPointSize(8)
        self.status.setFont(sf)
        self.status.setStyleSheet(f"color: {MAGENTA}; background: transparent;")
        lay.addWidget(self.status)
        lay.addStretch(1)
        self.b_min = TitleButton("─", CYAN, "Minimise")
        self.b_max = TitleButton("▢", CYAN, "Maximise")
        self.b_close = TitleButton("✕", "#ff3860", "Close")
        for b in (self.b_min, self.b_max, self.b_close):
            lay.addWidget(b)
        self.b_min.clicked.connect(win.showMinimized)
        self.b_max.clicked.connect(win.toggle_max)
        self.b_close.clicked.connect(win.close)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.win.windowHandle():
            self.win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e):
        self.win.toggle_max()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG))
        p.setPen(QPen(QColor(CYAN), 1))
        p.setOpacity(0.35)
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


# ---------------------------------------------------------------- web page: route links / popups
class Page(QWebEnginePage):
    def __init__(self, profile, parent, base):
        super().__init__(profile, parent)
        self.base = base
        self._popups = []

    def acceptNavigationRequest(self, url, nav_type, is_main):
        if is_main and url.scheme() in ("http", "https") and not url.toString().startswith(self.base):
            QDesktopServices.openUrl(url)   # external site → system browser
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main)

    def createWindow(self, _type):
        # window.open(...) → catch the first real URL and hand it to the system browser
        # (reports, Maps, Mapillary, Street View); also works for open("about:blank") then .location = url
        page = QWebEnginePage(self.profile(), self)
        self._popups.append(page)

        def go(url, page=page):
            if url.isValid() and url.scheme() in ("http", "https"):
                QDesktopServices.openUrl(url)
                self._popups.remove(page)
                page.deleteLater()
        page.urlChanged.connect(go)
        return page


# ---------------------------------------------------------------- main window
class Window(QWidget):
    def __init__(self, url, server):
        super().__init__()
        self.server = server
        self.setWindowTitle("GHOSTGRID")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setMinimumSize(1000, 640)
        self.setMouseTracking(True)
        self.setStyleSheet(f"background: {BG};")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(BORDER, BORDER, BORDER, BORDER)
        lay.setSpacing(0)
        self.bar = TitleBar(self)
        lay.addWidget(self.bar)

        profile = QWebEngineProfile("ghostgrid", self)   # persistent storage under ~/.local/share/ghostgrid/QtWebEngine
        profile.downloadRequested.connect(self.on_download)
        self.view = QWebEngineView(self)
        self.page = Page(profile, self.view, url)
        self.page.setBackgroundColor(QColor(BG))
        s = self.page.settings()
        s.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)   # boot sounds without a click
        s.setAttribute(QWebEngineSettings.JavascriptCanAccessClipboard, True)
        s.setAttribute(QWebEngineSettings.FullScreenSupportEnabled, True)
        self.page.featurePermissionRequested.connect(self.on_permission) if hasattr(self.page, "featurePermissionRequested") else None
        self.view.setPage(self.page)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.view)

        self.loader = QLabel(self.view)   # neon "starting" screen until the server answers
        self.loader.setAlignment(Qt.AlignCenter)
        self.loader.setStyleSheet(f"color: {CYAN}; background: {BG}; font-family: monospace; font-size: 15px; letter-spacing: 3px;")
        self.loader.setText("▓▒░  GHOSTGRID // starting local engine  ░▒▓")
        self.loader.show()

        self.url = url
        self.tries = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll_server)
        self.timer.start(250)

        st = QSettings("ghostgrid", "window")
        geo = st.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1500, 950)
        if st.value("maximized", False) in (True, "true"):
            QTimer.singleShot(0, self.showMaximized)

    # server readiness
    def poll_server(self):
        self.tries += 1
        if self.server.poll() is not None:
            self.timer.stop()
            self.loader.setStyleSheet(self.loader.styleSheet().replace(CYAN, "#ff3860"))
            self.loader.setText(f"✗ the GHOSTGRID engine stopped (exit {self.server.returncode}).\nSee {LOG}")
            return
        try:
            urllib.request.urlopen(self.url, timeout=1)
        except Exception:
            dots = "." * (self.tries % 4)
            self.loader.setText(f"▓▒░  GHOSTGRID // starting local engine{dots:<3}  ░▒▓")
            return
        self.timer.stop()
        self.view.load(QUrl(self.url))
        self.view.loadFinished.connect(lambda ok: self.loader.hide())

    def resizeEvent(self, e):
        self.loader.setGeometry(0, 0, self.view.width(), self.view.height())
        super().resizeEvent(e)

    def toggle_max(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange:
            m = self.isMaximized()
            self.layout().setContentsMargins(*(0, 0, 0, 0) if m else (BORDER,) * 4)
            self.bar.b_max.setText("❐" if m else "▢")
        super().changeEvent(e)

    # glowing border
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG))
        if not self.isMaximized():
            for i, a in enumerate((0.12, 0.22, 0.5)):
                c = QColor(CYAN)
                c.setAlphaF(a)
                p.setPen(QPen(c, 1))
                p.drawRect(self.rect().adjusted(BORDER - 3 + i, BORDER - 3 + i, -(BORDER - 3 + i) - 1, -(BORDER - 3 + i) - 1))

    # edge resizing (frameless)
    def edges_at(self, pos):
        if self.isMaximized():
            return Qt.Edges()
        r, m, ed = self.rect(), BORDER + 2, Qt.Edges()
        if pos.x() <= m:
            ed |= Qt.LeftEdge
        if pos.x() >= r.width() - m:
            ed |= Qt.RightEdge
        if pos.y() <= m:
            ed |= Qt.TopEdge
        if pos.y() >= r.height() - m:
            ed |= Qt.BottomEdge
        return ed

    def mouseMoveEvent(self, e):
        ed = self.edges_at(e.position().toPoint())
        cur = {Qt.LeftEdge: Qt.SizeHorCursor, Qt.RightEdge: Qt.SizeHorCursor, Qt.TopEdge: Qt.SizeVerCursor, Qt.BottomEdge: Qt.SizeVerCursor,
               Qt.LeftEdge | Qt.TopEdge: Qt.SizeFDiagCursor, Qt.RightEdge | Qt.BottomEdge: Qt.SizeFDiagCursor,
               Qt.RightEdge | Qt.TopEdge: Qt.SizeBDiagCursor, Qt.LeftEdge | Qt.BottomEdge: Qt.SizeBDiagCursor}.get(ed)
        self.setCursor(cur) if cur is not None else self.unsetCursor()

    def mousePressEvent(self, e):
        ed = self.edges_at(e.position().toPoint())
        if e.button() == Qt.LeftButton and ed and self.windowHandle():
            self.windowHandle().startSystemResize(ed)

    # downloads → ~/Downloads (never overwrite)
    def on_download(self, d: QWebEngineDownloadRequest):
        folder = Path.home() / "Downloads"
        folder.mkdir(exist_ok=True)
        name = d.downloadFileName() or "ghostgrid-download"
        stem, suf, n = Path(name).stem, Path(name).suffix, 1
        while (folder / name).exists():
            name = f"{stem} ({n}){suf}"
            n += 1
        d.setDownloadDirectory(str(folder))
        d.setDownloadFileName(name)
        d.accept()
        d.isFinishedChanged.connect(lambda: d.isFinished() and notify("Download saved", str(folder / name)))

    def on_permission(self, origin, feature):
        ok = origin.toString().startswith(self.url.rstrip("/"))
        self.page.setFeaturePermission(origin, feature, QWebEnginePage.PermissionGrantedByUser if ok else QWebEnginePage.PermissionDeniedByUser)

    def closeEvent(self, e):
        st = QSettings("ghostgrid", "window")
        st.setValue("maximized", self.isMaximized())
        if not self.isMaximized():
            st.setValue("geometry", self.saveGeometry())
        stop_server(self.server)
        self.view.setPage(None)          # release the page before its profile (clean WebEngine shutdown)
        self.page.deleteLater()
        super().closeEvent(e)


def notify(title, body):
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "GHOSTGRID", "-i", "ghostgrid", title, body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_server(proc):
    if proc and proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--enable-gpu-rasterization --ignore-gpu-blocklist")
    QApplication.setApplicationName("GHOSTGRID")
    QApplication.setOrganizationName("ghostgrid")
    QApplication.setDesktopFileName(APP_ID)   # taskbar icon / window grouping on KDE & GNOME
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())

    # single instance
    sock = QLocalSocket()
    sock.connectToServer(APP_ID)
    if sock.waitForConnected(300):
        sock.write(b"raise")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(APP_ID)
    ipc = QLocalServer()
    ipc.listen(APP_ID)

    LOG.parent.mkdir(parents=True, exist_ok=True)
    start_ollama()
    port = free_port()
    server = subprocess.Popen([sys.executable, str(APP_DIR / "server.py"), "--no-browser", "--port", str(port)],
                              stdout=open(LOG, "ab"), stderr=subprocess.STDOUT, start_new_session=True)
    win = Window(f"http://127.0.0.1:{port}/", server)
    win.show()
    shot = os.environ.get("GHOSTGRID_SELFTEST")   # dev: save a picture of this window only, then quit
    if shot:
        def snap():
            win.grab().save(shot)
            app.quit()
        win.view.loadFinished.connect(lambda ok: QTimer.singleShot(int(os.environ.get("GHOSTGRID_SELFTEST_MS", "9000")), snap))

    def raise_win():
        c = ipc.nextPendingConnection()
        if c:
            c.readAll()
        win.showNormal() if win.isMinimized() else None
        win.raise_()
        win.activateWindow()
    ipc.newConnection.connect(raise_win)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: app.quit())
    tick = QTimer()          # lets Python handle Ctrl+C while Qt runs
    tick.start(300)
    tick.timeout.connect(lambda: None)
    rc = app.exec()
    stop_server(server)
    return rc


if __name__ == "__main__":
    sys.exit(main())
