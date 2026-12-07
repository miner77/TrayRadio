#!/usr/bin/env python3
"""
TrayRadio - a lightweight system tray internet radio player for LXQt/Lubuntu.

* Plays streams with `mpv` as a clean background subprocess.
* Stations are loaded from `stations.json` and/or `stations.m3u` next to this
  script and are hot-reloaded whenever the files change.
* Volume is controlled through mpv's IPC socket and remembered between runs.
* Lives in the LXQt system tray (QSystemTrayIcon) - no main window.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, QFileSystemWatcher, QObject, QTimer
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

APP_DIR = Path(__file__).resolve().parent
JSON_FILE = APP_DIR / "stations.json"
M3U_FILE = APP_DIR / "stations.m3u"
ICONS_DIR = APP_DIR / "icons"
ICON_STOPPED_FILE = ICONS_DIR / "tray-radio-stopped.svg"
ICON_PLAYING_FILE = ICONS_DIR / "tray-radio-playing.svg"

CONFIG_DIR = (
    Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "tray-radio"
)
SETTINGS_FILE = CONFIG_DIR / "settings.json"

DEFAULT_VOLUME = 70
VOLUME_PRESETS = (100, 75, 50,  25)
VOLUME_STEP = 10
WHEEL_STEP = 5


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
            json.dumps({"SLAM!": "https://stream.slam.nl/slam"}, indent=2,
                       ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"[tray-radio] cannot create {JSON_FILE}: {exc}", file=sys.stderr)
        return
    print(f"[tray-radio] generated default {JSON_FILE}")


# --------------------------------------------------------------------------- #
# Settings (volume is remembered between runs)
# --------------------------------------------------------------------------- #
def load_settings() -> dict:
    """Read the persisted settings. Anything unreadable is ignored."""
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def save_settings(settings: dict) -> None:
    """Persist the settings atomically. Failures are non-fatal."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".tmp")
        tmp.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
    except OSError as exc:
        print(f"[tray-radio] cannot save settings: {exc}", file=sys.stderr)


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
        self.volume: int = DEFAULT_VOLUME
        self.muted: bool = False
        self._ipc_path: str | None = None
        self._ipc_dir: str | None = None

    # -- state -------------------------------------------------------------- #
    @property
    def is_playing(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @property
    def volume_label(self) -> str:
        if self.muted:
            return "muted"
        return f"{self.volume}%"

    def apply_settings(self, settings: dict) -> None:
        """Take volume/mute from the persisted settings."""
        volume = settings.get("volume")
        if isinstance(volume, (int, float)) and not isinstance(volume, bool):
            self.volume = max(0, min(100, int(volume)))
        muted = settings.get("muted")
        if isinstance(muted, bool):
            self.muted = muted

    def settings(self) -> dict:
        return {"volume": self.volume, "muted": self.muted}

    # -- mpv IPC ------------------------------------------------------------ #
    def _ipc(self, command: list) -> dict | None:
        """Send one command to mpv over its IPC socket."""
        if not self._ipc_path:
            return None
        payload = (json.dumps({"command": command}) + "\n").encode("utf-8")
        for _ in range(5):
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(2.0)
                    sock.connect(self._ipc_path)
                    sock.sendall(payload)
                    line = sock.makefile("rb").readline()
                if not line:
                    return None
                return json.loads(line.decode("utf-8", "replace"))
            except (FileNotFoundError, ConnectionRefusedError):
                # mpv has not created the socket yet - retry shortly.
                time.sleep(0.1)
            except (OSError, json.JSONDecodeError) as exc:
                print(f"[tray-radio] mpv IPC failed: {exc}", file=sys.stderr)
                return None
        return None

    # -- volume ------------------------------------------------------------- #
    def set_volume(self, percent: int) -> None:
        """Set the playback volume (0-100). Also unmutes when raised above 0."""
        self.volume = max(0, min(100, int(percent)))
        self._ipc(["set_property", "volume", self.volume])
        if self.muted and self.volume > 0:
            self.muted = False
            self._ipc(["set_property", "mute", False])

    def adjust_volume(self, delta: int) -> None:
        self.set_volume(self.volume + delta)

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self._ipc(["set_property", "mute", self.muted])

    # -- playback ----------------------------------------------------------- #
    def play(self, name: str, url: str) -> bool:
        """Start playback of `url`. Returns True when mpv was launched."""
        self.stop()
        if not shutil.which("mpv"):
            notify("TrayRadio", "mpv is not installed - cannot play audio.")
            print("[tray-radio] mpv not found in PATH", file=sys.stderr)
            return False

        ipc_dir = tempfile.mkdtemp(prefix="tray-radio-")
        ipc_path = str(Path(ipc_dir) / "mpv.sock")
        cmd = [
            "mpv",
            "--no-video",
            "--quiet",
            "--no-terminal",
            f"--input-ipc-server={ipc_path}",
            f"--volume={self.volume}",
        ]
        if self.muted:
            cmd.append("--mute")
        cmd += ["--", url]

        try:
            self.process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            print(f"[tray-radio] failed to start mpv: {exc}", file=sys.stderr)
            self.process = None
            shutil.rmtree(ipc_dir, ignore_errors=True)
            notify("TrayRadio", f"Could not start mpv: {exc}")
            return False

        self._ipc_dir, self._ipc_path = ipc_dir, ipc_path
        self.station_name, self.station_url = name, url
        self.last_name, self.last_url = name, url
        return True

    def stop(self) -> None:
        proc, self.process = self.process, None
        self.station_name = None
        self.station_url = None
        if proc is not None and proc.poll() is None:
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

        self._ipc_path = None
        if self._ipc_dir:
            shutil.rmtree(self._ipc_dir, ignore_errors=True)
            self._ipc_dir = None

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

        self.setIcon(self._icon(playing=False))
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
    def _icon(playing: bool) -> QIcon:
        """Prefer the bundled radio icons; fall back to theme icons."""
        path = ICON_PLAYING_FILE if playing else ICON_STOPPED_FILE
        if path.exists():
            return QIcon(str(path))
        return QIcon.fromTheme("audio-volume-high" if playing else "audio-volume-muted")

    def _watch_paths(self) -> None:
        watched = {str(p) for p in self.watcher.files() + self.watcher.directories()}
        wanted = {str(APP_DIR), str(JSON_FILE), str(M3U_FILE)}
        for path in wanted - watched:
            if os.path.exists(path) or path == str(APP_DIR):
                self.watcher.addPath(path)

    def _update_status(self) -> None:
        playing = self.player.is_playing
        self.setIcon(self._icon(playing=playing))
        if playing:
            self.setToolTip(
                f"TrayRadio - {self.player.station_name} - vol {self.player.volume_label}"
            )
        else:
            self.setToolTip(f"TrayRadio - stopped - vol {self.player.volume_label}")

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
        self._build_volume_menu()
        self.menu.addSeparator()

        quit_action = self.menu.addAction("Quit")
        quit_action.triggered.connect(self.quit_app)
        self.menu.addAction(quit_action)

    def _build_volume_menu(self) -> None:
        volume_menu = self.menu.addMenu("Volume")
        volume_menu.setToolTip("Scroll on the tray icon to change the volume")

        louder = volume_menu.addAction(f"Increase  (+{VOLUME_STEP}%)")
        louder.triggered.connect(lambda: self.adjust_volume(VOLUME_STEP))
        quieter = volume_menu.addAction(f"Decrease  (-{VOLUME_STEP}%)")
        quieter.triggered.connect(lambda: self.adjust_volume(-VOLUME_STEP))

        mute_action = volume_menu.addAction("Unmute" if self.player.muted else "Mute")
        mute_action.triggered.connect(self.toggle_mute)

        volume_menu.addSeparator()
        for preset in VOLUME_PRESETS:
            action = volume_menu.addAction(f"{preset}%")
            action.setCheckable(True)
            action.setChecked(
                not self.player.muted and self.player.volume == preset
            )
            action.triggered.connect(
                lambda _checked=False, p=preset: self.set_volume(p)
            )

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

    def set_volume(self, percent: int) -> None:
        self.player.set_volume(percent)
        self._after_volume_change()

    def adjust_volume(self, delta: int) -> None:
        self.player.adjust_volume(delta)
        self._after_volume_change()

    def toggle_mute(self) -> None:
        self.player.toggle_mute()
        self._after_volume_change()

    def _after_volume_change(self) -> None:
        save_settings(self.player.settings())
        self._update_status()
        self._rebuild_menu()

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
        save_settings(self.player.settings())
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
    def event(self, event: QEvent) -> bool:
        """Scroll on the tray icon changes the volume."""
        if event.type() == QEvent.Type.Wheel:
            delta = event.angleDelta().y()
            if delta:
                self.adjust_volume(WHEEL_STEP if delta > 0 else -WHEEL_STEP)
                return True
        return super().event(event)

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
    tray.player.apply_settings(load_settings())
    tray.stations = load_stations()
    tray._rebuild_menu()
    tray._update_status()
    tray.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
