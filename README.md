# TrayRadio

A small system-tray internet radio player for LXQt / Lubuntu, written in
Python 3 with PyQt6 and mpv.

* Lives entirely in the LXQt panel tray - no main window.
* Plays any `mpv`-compatible stream (MP3, AAC, AAC+, HLS).
* Volume slider, mute and pause live in the right-click menu.
* Station list is plain text (`stations.json` + `stations.m3u`) and reloads
  automatically when you save the file - no restart needed.
* Starts in seconds, uses a single `mpv` child process while playing.

## Requirements

```bash
sudo apt-get install python3-pyqt6 mpv libnotify-bin
```

* LXQt panel with a system-tray host (LXQt provides one by default).
* No icon theme is required - TrayRadio ships its own radio icons. If the
  bundled icons are missing it falls back to the theme icons
  `audio-volume-muted` / `audio-volume-high`.

## Install

```bash
git clone https://github.com/miner77/TrayRadio.git
cd TrayRadio
./install.sh                 # -> ~/.local/share/tray-radio
./install.sh --autostart     # also register for session autostart
```

The installer copies the app and its icons to `~/.local/share/tray-radio`,
keeps any `stations.json` / `stations.m3u` you already edited there, installs
the app icon into `~/.local/share/icons/hicolor/scalable/apps/` and writes a
desktop entry to `~/.local/share/applications/tray-radio.desktop` with the
correct absolute path.

Remove it again with:

```bash
./install.sh --uninstall
```

## Run

```bash
~/.local/share/tray-radio/tray_radio.py
```

or straight from a checkout:

```bash
cd TrayRadio && ./tray_radio.py
```

### Mouse behaviour

| Action | Result |
| ------ | ------ |
| Left click  | Opens the station menu (stations, stop, edit, reload, quit) |
| Right click | Opens the control menu: **volume slider, mute, pause** |
| Middle click | Stop, or resume the last station you played |
| Scroll up / down | Volume up / down by 5% |

The two menus are deliberately kept apart: the left-click menu is about *what
to play*, the right-click menu is about *how it sounds*.

### Left-click menu

* The station list - the station that is playing is marked with `*`
* **Stop**
* **Edit Station File** - opens `stations.json` with your default application
* **Reload Stations** - re-reads the station files by hand
* **Quit**

### Right-click menu

* **Volume slider** - drag it to set the level (0-100%)
* **Mute** / **Unmute**
* **Pause** / **Resume**

Pause keeps the connection open and the buffer filled, so resuming is
instant - no rebuffering, no dropped stream.

The tray icon is a grey radio when stopped and a blue radio with broadcast
waves while playing; the tooltip shows the current station, the volume and
whether playback is paused. Every state change raises a desktop notification.

## Volume

* Drag the slider in the right-click menu, or scroll over the tray icon
  (5% per notch).
* The level and the mute state are stored in
  `~/.config/tray-radio/settings.json` and restored on the next start, and
  are applied to `mpv` at launch.
* The level is controlled through `mpv`'s IPC socket
  (`--input-ipc-server`), so changing it never interrupts the stream - no
  restart, no rebuffering.

## Configuring stations

The app reads two files that live next to the executable:

* `stations.json` - a JSON object of `{"Station name": "Stream URL"}`
* `stations.m3u` - a standard M3U playlist, `#EXTINF` titles become names

Both are merged; entries in `stations.json` win when a name appears twice.
Save the file and the menu updates within a second - `QFileSystemWatcher`
picks up the change. The menu also has an explicit **Reload Stations** item.

Example `stations.json`:

```json
{
  "Radio 538": "https://playerservices.streamtheworld.com/api/livestream-redirect/RADIO538.mp3",
  "SLAM!": "https://playerservices.streamtheworld.com/api/livestream-redirect/SLAM_AAC_SC.mp3"
}
```

Example `stations.m3u`:

```
#EXTM3U
#EXTINF:-1,SomaFM Groove Salad
https://ice2.somafm.com/groovesalad-128-mp3
```

**Edit Station File** in the tray menu opens the list with your default
application (`xdg-open`).

### Included streams

`stations.json` ships with the ten SLAM! channels from
[slam.nl/programmering](https://www.slam.nl/programmering), each pointing at
its StreamTheWorld **AAC** mount:

| Channel | Mount |
| ------- | ----- |
| SLAM! | `SLAM_AAC_SC` |
| SLAM! NON-STOP | `WEB10_AAC_SC` |
| SLAM! HOUSUH IN DE PAUZUH | `WEB16_AAC_SC` |
| SLAM! MIXMARATHON | `WEB13_AAC_SC` |
| SLAM! '90s | `WEB08_AAC_SC` |
| SLAM! '00s | `WEB15_AAC_SC` |
| SLAM! '10s | `WEB14_AAC_SC` |
| SLAM! THE BOOM ROOM | `WEB12_AAC_SC` |
| SLAM! WKNDMX | `WEB11_AAC_SC` |
| SLAM! JUIZE | `WEB09_AAC_SC` |

Each mount has an MP3 twin (`*_MP3_SC`). Measured on the live streams:

| | MP3 | AAC |
| --- | --- | --- |
| Codec | MPEG-1 Layer III, 128 kbps CBR | AAC-LC, 96 kbps |
| Sample rate | 44.1 kHz stereo | 44.1 kHz stereo |
| Data per hour | 57.6 MB | 43.2 MB (-25%) |

At 96 kbps AAC-LC is the more efficient codec, so the AAC mounts sound equal
to or better than the 128 kbps MP3 ones while sending a quarter less data.
Swap `_AAC_SC` for `_MP3_SC` in a URL if you need the widest compatibility
with old hardware players.

## Autostart

Either use `./install.sh --autostart`, or in LXQt open
**Session Settings -> Autostart** and add `tray-radio.desktop`. The entry in
`~/.config/autostart/` is picked up by the XDG autostart spec.

## Troubleshooting

* **No icon in the panel** - a tray host must be running. Under LXQt the
  panel provides one; check `lxqt-panel --plugin systemtray`.
* **"mpv is not installed"** - install `mpv`, it is the only playback engine.
* **Nothing happens when clicking a station** - test the URL manually:
  `mpv --no-video --ao=null "<url>"`.
* **Menu is empty** - both station files failed to parse; the reason is
  printed on the terminal that started the app.
* **Volume changes have no effect** - `mpv` has to be recent enough to
  support `--input-ipc-server` (any version from 2016 onwards does).

## Development

```bash
python3 -m py_compile tray_radio.py        # syntax check
python3 -m unittest discover -s tests -v   # unit tests
./tray_radio.py                             # run from the checkout
```

Layout:

```
tray_radio.py            application
stations.json            station list (JSON)
stations.m3u             station list (M3U)
icons/                   bundled tray + app icons (SVG)
desktop/                 desktop entry template (@APP_DIR@ placeholder)
install.sh               user-level installer / uninstaller
tests/                   unit tests
```
