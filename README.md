# TrayRadio

A small system-tray internet radio player for LXQt / Lubuntu, written in
Python 3 with PyQt6 and mpv.

* Lives entirely in the LXQt panel tray - no main window.
* Plays any `mpv`-compatible stream (MP3, AAC+, HLS).
* Station list is plain text (`stations.json` + `stations.m3u`) and reloads
  automatically when you save the file - no restart needed.
* Starts in seconds, uses a single `mpv` child process while playing.

## Requirements

```bash
sudo apt-get install python3-pyqt6 mpv libnotify-bin
```

* LXQt panel with a system-tray host (LXQt provides one by default).
* Theme icons named `audio-volume-muted` and `audio-volume-high`
  (any standard icon theme, e.g. breeze or papirus).

## Install

```bash
git clone https://github.com/miner77/TrayRadio.git
cd TrayRadio
./install.sh                 # -> ~/.local/share/tray-radio
./install.sh --autostart     # also register for session autostart
```

The installer copies the app to `~/.local/share/tray-radio`, keeps any
`stations.json` / `stations.m3u` you already edited there, and writes a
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
| Left click  | Opens the station menu at the cursor |
| Middle click | Stop, or resume the last station you played |
| Right click | Same menu as left click (standard tray behaviour) |

The tray icon is muted while stopped and shows a speaker while playing; the
tooltip shows the current station. Every state change raises a desktop
notification.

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
  "SLAM!": "http://stream.slam.nl/slam"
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

`stations.json` ships with Slovak STVR streams (Slovensko, FM, Regina +
regions, Klasika, Devin, Junior, RSI, Patria, Litera, Rada), Radio 538 and
SLAM!; `stations.m3u` adds 538 TOP 50 and four SomaFM channels.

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
* **Icons look wrong** - install an icon theme that provides
  `audio-volume-muted` / `audio-volume-high`.

## Development

```bash
python3 -m py_compile tray_radio.py   # syntax check
./tray_radio.py                        # run from the checkout
```

Layout:

```
tray_radio.py            application
stations.json            station list (JSON)
stations.m3u             station list (M3U)
desktop/                 desktop entry template (@APP_DIR@ placeholder)
install.sh               user-level installer / uninstaller
```
