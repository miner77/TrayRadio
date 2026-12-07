"""Tests for the tray menu layout.

The left-click menu holds the stations, the right-click menu holds only the
volume slider, mute and pause.  These run headless via the offscreen platform.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import tray_radio as tr  # noqa: E402


class MenuLayoutTests(unittest.TestCase):
    app: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.app = QApplication.instance() or QApplication([])
        except Exception as exc:  # pragma: no cover - depends on the platform plugins
            raise unittest.SkipTest(f"no usable Qt platform: {exc}")

    def make_tray(self) -> tr.TrayRadio:
        tray = tr.TrayRadio(self.app)
        tray.stations = tr.load_stations()
        tray._rebuild_menu()
        return tray

    @staticmethod
    def labels(menu) -> list[str]:
        return [a.text() for a in menu.actions() if a.text()]

    def test_left_menu_has_no_volume_entry(self) -> None:
        tray = self.make_tray()
        labels = self.labels(tray.menu)
        self.assertNotIn("Volume", labels)
        self.assertNotIn("Mute", labels)
        self.assertNotIn("Pause", labels)
        self.assertIn("Quit", labels)
        self.assertIn("Stop", labels)

    def test_left_menu_lists_stations(self) -> None:
        tray = self.make_tray()
        # station labels are indented with spaces to align under the `*` marker
        labels = [label.strip() for label in self.labels(tray.menu)]
        self.assertIn("SLAM!", labels)

    def test_context_menu_only_has_mute_and_pause(self) -> None:
        tray = self.make_tray()
        labels = self.labels(tray.context_menu)
        self.assertEqual(labels, ["Mute", "Pause"])

    def test_context_menu_has_a_volume_slider(self) -> None:
        tray = self.make_tray()
        self.assertEqual(tray.volume_slider.minimum(), 0)
        self.assertEqual(tray.volume_slider.maximum(), 100)
        self.assertEqual(tray.volume_slider.value(), tray.player.volume)

    def test_slider_drives_the_player(self) -> None:
        tray = self.make_tray()
        tray.volume_slider.setValue(33)
        self.assertEqual(tray.player.volume, 33)

    def test_pause_action_disabled_when_stopped(self) -> None:
        tray = self.make_tray()
        self.assertFalse(tray.pause_action.isEnabled())

    def test_slider_is_embedded_in_the_context_menu(self) -> None:
        from PyQt6.QtWidgets import QWidgetAction
        tray = self.make_tray()
        widget_actions = [
            a for a in tray.context_menu.actions() if isinstance(a, QWidgetAction)
        ]
        self.assertEqual(len(widget_actions), 1)
        self.assertIs(widget_actions[0].defaultWidget(), tray.volume_slider.parentWidget())
        self.assertIsNotNone(tray.volume_slider)


if __name__ == "__main__":
    unittest.main()
