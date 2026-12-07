#!/usr/bin/env python3
"""
TrayRadio - a lightweight system tray internet radio player for LXQt/Lubuntu.

* Plays streams with `mpv` as a clean background subprocess.
* Stations are loaded from `stations.json` and/or `stations.m3u` next to this
  script and are hot-reloaded whenever the files change.
* Lives in the LXQt system tray (QSystemTrayIcon) - no main window.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

APP_DIR = Path(__file__).resolve().parent
JSON_FILE = APP_DIR / "stations.json"
M3U_FILE = APP_DIR / "stations.m3u"

ICON_STOPPED = "audio-volume-muted"
ICON_PLAYING = "audio-volume-high"

DEFAULT_STATIONS = {
    "Radio_FM": "https://stream.radiofm.sk/radiofm.mp3",
    "Radio_Regina": "https://stream.regina.sk/regina128.mp3",
    "Radio_Slovensko": "https://slim.sme.sk/live/128.m3u8",
    "SomaFM_Groove_Salad": "https://ice2.somafm.com/groovesalad-128-mp3",
    "SomaFM_Drone_Zone": "https://ice2.somafm.com/dronezone-128-mp3",
    "SomaFM_Secret_Agent": "https://ice2.somafm.com/secretagent-128-mp3",
}


# --------------------------------------------------------------------------- #
# Station loading
# --------------------------------------------------------------------------- #
def parse_json_stations(path: Path) -> dict[str, str]:
    """Read a {"Station Name": "Stream URL"} mapping. Malformed entries are skipped."""
    stations: dict[str, str] = {}
    if not path.exists():
        return stations
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[tray-radio] cannot read {path.name}: {exc}", file=sys.stderr)
        return stations

    if not isinstance(raw, dict):
        print(f"[tray-radio] {path.name} must contain a JSON object", file=sys.stderr)
        return stations

    for name, url in raw.items():
        if not isinstance(name, str) or not isinstance(url, str):
            continue
        name, url = name.strip(), url.strip()
        if name and url:
            stations[name] = url
    return stations


def parse_m3u_stations(path: Path) -> dict[str, str]:
    """Read an #EXTM3U playlist. #EXTINF titles are used as station names."""
    stations: dict[str, str] = {}
    if not path.exists():
        return stations
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        print(f"[tray-radio] cannot read {path.name}: {exc}", file=sys.stderr)
        return stations

    pending_name: str | None = None
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            # #EXTINF:-1 tvg-logo="x",Station Name
            _, _, remainder = line.partition("#EXTINF:")
            _, _, title = remainder.rpartition(",")
            pending_name = title.strip() or None
        elif line.startswith("#"):
            continue  # any other comment / directive
        else:
            name = pending_name or _name_from_url(line)
            if name and line not in stations.values():
                stations[name] = line
            pending_name = None
    return stations


def _name_from_url(url: str) -> str:
    """Derive a readable station name from a stream URL."""
    tail = url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    stem = tail.rsplit(".", 1)[0] if "." in tail else tail
    return stem.replace("_", " ").replace("-", " ").strip() or url


def load_stations() -> list[tuple[str, str]]:
    """Merge stations.json and stations.m3u into an ordered list of (name, url)."""
    merged: dict[str, str] = {}
    for name, url in parse_json_stations(JSON_FILE).items():
        merged[name] = url
    for name, url in parse_m3u_stations(M3U_FILE).items():
        merged.setdefault(name, url)  # JSON entries win on name clashes
    return list(merged.items())


def ensure_default_station_file() -> None:
    """Create a starter stations.json when the user has none."""
    if JSON_FILE.exists() or M3U_FILE.exists():
        return
    try:
        JSON_FILE.write_text(
            json.dumps(DEFAULT_STATIONS, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"[tray-radio] cannot create {JSON_FILE}: {exc}", file=sys.stderr)
        return
    print(f"[tray-radio] generated default {JSON_FILE}")


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
def notify(summary: str, body: str = "") -> None:
    """Best-effort desktop notification through notify-send."""
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "--app-name=TrayRadio", summary, body],
            check=False,
            timeout=5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        pass


# --------------------------------------------------------------------------- #
# Player
# --------------------------------------------------------------------------- #
class Player(QObject):
    """Wraps the `mpv` subprocess that does the actual decoding."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process: subprocess.Popen[bytes] | None = None
        self.station_name: str | None = None
        self.station_url: str | None = None
        self.last_name: str | None = None
        self.last_url: str | None = None

    @property
    def is_playing(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def play(self, name: str, url: str) -> bool:
        """Start playback of `url`. Returns True when mpv was launched."""
        self.stop()
        if not shutil.which("mpv"):
            notify("TrayRadio", "mpv is not installed - cannot play audio.")
            print("[tray-radio] mpv not found in PATH", file=sys.stderr)
            return False
        try:
            self.process = subprocess.Popen(
                [
                    "mpv",
                    "--no-video",
                    "--quiet",
                    "--no-terminal",
                    "--",
                    url,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            print(f"[tray-radio] failed to start mpv: {exc}", file=sys.stderr)
            self.process = None
            notify("TrayRadio", f"Could not start mpv: {exc}")
            return False

        self.station_name, self.station_url = name, url
        self.last_name, self.last_url = name, url
        return True

    def stop(self) -> None:
        proc, self.process = self.process, None
        self.station_name = None
        self.station_url = None
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def toggle(self) -> None:
        """Middle-click behaviour: stop, or resume the last station."""
        if self.is_playing:
            self.stop()
        elif self.last_name and self.last_url:
            self.play(self.last_name, self.last_url)


# --------------------------------------------------------------------------- #
# Tray icon
# --------------------------------------------------------------------------- #
class TrayRadio(QSystemTrayIcon):
    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self.app = app
        self.player = Player(self)
        self.stations: list[tuple[str, str]] = []
        self.watcher = QFileSystemWatcher(self)

        self.setIcon(self._icon(ICON_STOPPED))
        self.setToolTip("TrayRadio - stopped")
        self.activated.connect(self._on_activated)

        self.menu = QMenu()
        self._rebuild_menu()
        self.setContextMenu(self.menu)

        self.watcher.directoryChanged.connect(self._reload)
        self.watcher.fileChanged.connect(self._reload)
        self._watch_paths()

        # Poll for mpv exiting on its own (e.g. stream dropped).
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._check_player)
        self._poll_timer.start(2000)

    # -- icons / status ----------------------------------------------------- #
    @staticmethod
    def _icon(name: str) -> QIcon:
        return QIcon.fromTheme(name)

    def _watch_paths(self) -> None:
        watched = {str(p) for p in self.watcher.files() + self.watcher.directories()}
        wanted = {str(APP_DIR), str(JSON_FILE), str(M3U_FILE)}
        for path in wanted - watched:
            if os.path.exists(path) or path == str(APP_DIR):
                self.watcher.addPath(path)

    def _update_status(self) -> None:
        if self.player.is_playing:
            self.setIcon(self._icon(ICON_PLAYING))
            self.setToolTip(f"TrayRadio - {self.player.station_name}")
        else:
            self.setIcon(self._icon(ICON_STOPPED))
            self.setToolTip("TrayRadio - stopped")

    # -- menu --------------------------------------------------------------- #
    def _rebuild_menu(self) -> None:
        self.menu.clear()

        title = self.menu.addAction("TrayRadio")
        title.setEnabled(False)
        self.menu.addSeparator()

        if not self.stations:
            empty = self.menu.addAction("(no stations configured)")
            empty.setEnabled(False)
        else:
            for name, url in self.stations:
                active = self.player.is_playing and name == self.player.station_name
                label = f"* {name}" if active else f"   {name}"
                action = self.menu.addAction(label)
                action.setToolTip(url)
                action.triggered.connect(
                    lambda _checked=False, n=name, u=url: self.play_station(n, u)
                )

        self.menu.addSeparator()

        self.stop_action = self.menu.addAction("Stop")
        self.stop_action.setEnabled(self.player.is_playing)
        self.stop_action.triggered.connect(self.stop_playback)

        self.edit_action = self.menu.addAction("Edit Station File")
        self.edit_action.triggered.connect(self.edit_station_file)
        self.menu.addAction(self.edit_action)

        self.reload_action = self.menu.addAction("Reload Stations")
        self.reload_action.triggered.connect(self._reload)
        self.menu.addAction(self.reload_action)

        self.menu.addSeparator()
        quit_action = self.menu.addAction("Quit")
        quit_action.triggered.connect(self.quit_app)
        self.menu.addAction(quit_action)

    # -- actions ------------------------------------------------------------ #
    def play_station(self, name: str, url: str) -> None:
        if not self.player.play(name, url):
            self._update_status()
            self._rebuild_menu()
            return
        self._update_status()
        self._rebuild_menu()
        notify(f"Now playing: {name}", url)

    def stop_playback(self) -> None:
        if not self.player.is_playing:
            return
        name = self.player.station_name or "station"
        self.player.stop()
        self._update_status()
        self._rebuild_menu()
        notify("Stopped", f"Stopped playing {name}")

    def edit_station_file(self) -> None:
        target = JSON_FILE if JSON_FILE.exists() else (
            M3U_FILE if M3U_FILE.exists() else JSON_FILE
        )
        if not target.exists():
            ensure_default_station_file()
        opener = shutil.which("xdg-open")
        if not opener:
            notify("TrayRadio", "xdg-open is not available.")
            return
        try:
            subprocess.Popen(
                [opener, str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            notify("TrayRadio", f"Could not open {target.name}: {exc}")

    def quit_app(self) -> None:
        self.player.stop()
        self.app.quit()

    # -- reload ------------------------------------------------------------- #
    def _reload(self, _path: str = "") -> None:
        """Re-read the station files and rebuild the menu."""
        # Editors replace files, so the watcher path may disappear - re-add it.
        # Two passes: once quickly, once after the editor finished writing.
        QTimer.singleShot(150, self._watch_paths)
        QTimer.singleShot(800, self._watch_paths)
        self.stations = load_stations()
        self._rebuild_menu()
        print(f"[tray-radio] reloaded {len(self.stations)} station(s)", file=sys.stderr)

    # -- tray events -------------------------------------------------------- #
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self.player.toggle()
            self._update_status()
            self._rebuild_menu()
            if self.player.is_playing:
                notify(f"Now playing: {self.player.station_name}",
                       self.player.station_url or "")
            else:
                notify("Stopped", "Playback stopped")
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            # Show the menu right at the tray icon position.
            self._rebuild_menu()
            self.menu.popup(QCursor.pos())

    def _check_player(self) -> None:
        """Detect an mpv process that exited by itself."""
        proc = self.player.process
        if proc is not None and not self.player.is_playing:
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            name = self.player.station_name or "station"
            self.player.process = None
            self.player.station_name = None
            self.player.station_url = None
            self._update_status()
            self._rebuild_menu()
            notify("Playback ended", f"{name} stopped unexpectedly")


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main() -> int:
    ensure_default_station_file()

    app = QApplication(sys.argv)
    app.setApplicationName("TrayRadio")
    app.setDesktopFileName("tray-radio")
    app.setQuitOnLastWindowClosed(False)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        print(
            "[tray-radio] no system tray available - is a tray host running?",
            file=sys.stderr,
        )
        return 1

    tray = TrayRadio(app)
    tray.stations = load_stations()
    tray._rebuild_menu()
    tray._update_status()
    tray.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
