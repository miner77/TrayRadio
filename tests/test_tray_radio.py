"""Unit tests for the non-GUI parts of TrayRadio.

Run with:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import tray_radio as tr


class FakeIpcServer:
    """A minimal stand-in for mpv's IPC unix socket."""

    def __init__(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="tray-radio-test-")
        self.path = str(Path(self.dir) / "mpv.sock")
        self.received: list[dict] = []
        self._stop = threading.Event()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(4)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.server.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2)
                try:
                    data = b""
                    while not data.endswith(b"\n"):
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    if data:
                        self.received.append(json.loads(data.decode("utf-8")))
                        conn.sendall(b'{"error_code":0,"data":null}\n')
                except (OSError, json.JSONDecodeError):
                    pass

    def close(self) -> None:
        self._stop.set()
        try:
            self.server.close()
        except OSError:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


class StationParsingTests(unittest.TestCase):
    def test_parse_json_stations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stations.json"
            path.write_text(
                json.dumps({"A": "http://a/1.mp3", "B": "http://b/2.mp3", "C": 5}),
                encoding="utf-8",
            )
            stations = tr.parse_json_stations(path)
            self.assertEqual(stations, {"A": "http://a/1.mp3", "B": "http://b/2.mp3"})

    def test_parse_json_invalid_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stations.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(tr.parse_json_stations(path), {})

    def test_parse_m3u_stations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stations.m3u"
            path.write_text(
                "#EXTM3U\n"
                "#EXTINF:-1,SomaFM Groove Salad\n"
                "https://ice2.somafm.com/groovesalad-128-mp3\n"
                "https://example.invalid/plain.mp3\n",
                encoding="utf-8",
            )
            stations = tr.parse_m3u_stations(path)
            self.assertEqual(
                stations,
                {
                    "SomaFM Groove Salad": "https://ice2.somafm.com/groovesalad-128-mp3",
                    "plain": "https://example.invalid/plain.mp3",
                },
            )

    def test_name_from_url(self) -> None:
        self.assertEqual(tr._name_from_url("https://x/y/stream_name.mp3"), "stream name")
        self.assertEqual(tr._name_from_url("https://x/y/stream"), "stream")


class SettingsTests(unittest.TestCase):
    def test_roundtrip(self) -> None:
        original_dir, original_file = tr.CONFIG_DIR, tr.SETTINGS_FILE
        with tempfile.TemporaryDirectory() as tmp:
            tr.CONFIG_DIR = Path(tmp) / "cfg"
            tr.SETTINGS_FILE = tr.CONFIG_DIR / "settings.json"
            try:
                tr.save_settings({"volume": 42, "muted": True})
                self.assertEqual(tr.load_settings(), {"volume": 42, "muted": True})
            finally:
                tr.CONFIG_DIR, tr.SETTINGS_FILE = original_dir, original_file

    def test_missing_settings(self) -> None:
        original_file = tr.SETTINGS_FILE
        tr.SETTINGS_FILE = Path("/nonexistent-dir-xyz/settings.json")
        try:
            self.assertEqual(tr.load_settings(), {})
        finally:
            tr.SETTINGS_FILE = original_file


class PlayerVolumeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeIpcServer()
        self.player = tr.Player()
        self.player._ipc_path = self.server.path

    def tearDown(self) -> None:
        self.server.close()

    def test_volume_is_clamped(self) -> None:
        self.player.set_volume(150)
        self.assertEqual(self.player.volume, 100)
        self.player.set_volume(-20)
        self.assertEqual(self.player.volume, 0)

    def test_volume_is_sent_to_mpv(self) -> None:
        self.player.set_volume(30)
        commands = [c["command"] for c in self.server.received]
        self.assertIn(["set_property", "volume", 30], commands)

    def test_unmute_when_raised(self) -> None:
        self.player.muted = True
        self.player.set_volume(50)
        self.assertFalse(self.player.muted)
        commands = [c["command"] for c in self.server.received]
        self.assertIn(["set_property", "mute", False], commands)

    def test_toggle_mute(self) -> None:
        self.player.toggle_mute()
        self.assertTrue(self.player.muted)
        commands = [c["command"] for c in self.server.received]
        self.assertIn(["set_property", "mute", True], commands)

    def test_adjust_volume(self) -> None:
        self.player.set_volume(50)
        self.player.adjust_volume(10)
        self.assertEqual(self.player.volume, 60)
        self.player.adjust_volume(-25)
        self.assertEqual(self.player.volume, 35)

    def test_settings_roundtrip(self) -> None:
        self.player.set_volume(55)
        settings = self.player.settings()
        restored = tr.Player()
        restored.apply_settings(settings)
        self.assertEqual(restored.volume, 55)
        self.assertFalse(restored.muted)

    def test_toggle_pause(self) -> None:
        self.player.toggle_pause()
        self.assertTrue(self.player.paused)
        commands = [c["command"] for c in self.server.received]
        self.assertIn(["set_property", "pause", True], commands)
        self.player.toggle_pause()
        self.assertFalse(self.player.paused)
        commands = [c["command"] for c in self.server.received]
        self.assertIn(["set_property", "pause", False], commands)

    def test_pause_does_not_change_volume(self) -> None:
        self.player.set_volume(45)
        self.player.toggle_pause()
        self.assertEqual(self.player.volume, 45)


if __name__ == "__main__":
    unittest.main()
