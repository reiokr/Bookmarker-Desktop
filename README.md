# Bookmarker Desktop

A native Linux desktop application for collecting, organizing and watching your bookmarks, YouTube videos and playlists — no browser, no web server, no account. Built with **PySide6 / Qt 6** and a local **SQLite** database, with your data staying on your own computer.

![Bookmarker Desktop](docs/screenshot.png)

## Highlights

- **Three-pane desktop UI** — smart collections (All, In progress, Favorites, Unwatched, Watched, Playlists, Web links, Recently added), categories and tags on the left; responsive card/list view with instant search and sorting in the middle; detail panel with description, chapters, notes, tags and personal timestamps on the right.
- **Built-in video player** (QtMultimedia) — remembers the saved position, saves progress locally with zero network requests, clickable chapters and timestamps, playback speed, volume memory, subtitle overlay (`.srt` / `.vtt`), fullscreen, previous/next in a playlist, open externally, and optional MPRIS2 support so KDE/GNOME media widgets and media keys control the player.
- **Unified adding** — paste one or many links (YouTube video, playlist, web page, local media file), clipboard suggestion, drag-and-drop, tray quick add. Metadata and thumbnails are fetched keylessly (YouTube public info + Open Graph) and cached locally for offline use.
- **YouTube & API quota settings** — one-click presets (Save mode — default, Quota-free mode, Full mode), individual toggles for comments (off / on click / automatic), replies and extra pages on demand, automatic playlist lookup, playlist page limit, channel playlists, related videos (with 100-unit warning), automatic statistics refresh, local cache retention, daily quota counter and safety limit, and graceful fallback when the quota is exhausted.
- **Data & backup** — legacy PostgreSQL dump import, browser bookmarks HTML import/export, JSON backup/restore, link checker, cache clearing.
- **Customisation** — Estonian and English UI, five themes (Nocturne, Ocean, Violet, Light, Aurora) plus follow-system, keyboard shortcuts, and a desktop launcher installer in Settings → General.
- **Private by design** — all bookmarks, playback positions, notes and cached thumbnails live in `~/.local/share/bookmarker-desktop`. No telemetry, no tracking, no background service.

## Requirements

- Linux desktop (developed on KDE / CachyOS, Python 3.14)
- Python 3.10+ and:
  - `PySide6>=6.6` (Qt 6 incl. QtMultimedia)
  - `requests>=2.31`
  - `beautifulsoup4>=4.12`
- Optional, for MPRIS media-key / desktop media-widget support: `python-dbus` and `PyGObject`.

On Arch / CachyOS:

```bash
sudo pacman -S --needed python-pyside6 python-requests python-beautifulsoup4 python-dbus python-gobject
```

On other distributions install the equivalent packages, or use pip:

```bash
python3 -m pip install --user -r requirements-desktop.txt
```

The `bookmarker-desktop` launcher prefers a Python interpreter that can `import PySide6`; if the current interpreter lacks it, it re-executes with `/usr/bin/python3`, where the system packages live.

## Run it

```bash
git clone https://github.com/reiokr/Bookmarker-Desktop.git
cd Bookmarker-Desktop
./bookmarker-desktop
```

Other entry points:

```bash
python3 main.py                # same launcher
python3 -m bookmarker_desktop  # run the package directly
```

On first start the app registers itself as a normal Linux application:

- application-menu entry `~/.local/share/applications/bookmarker-desktop.desktop`
- launcher wrapper `~/.local/bin/bookmarker-desktop`
- SVG icon `~/.local/share/icons/hicolor/scalable/apps/bookmarker-desktop.svg`
- convenience shortcut on the desktop (`~/Desktop/Bookmarker.desktop`, or the localized desktop directory when `xdg-user-dir` is available)

After that you can start Bookmarker from the application menu or desktop like any other Linux app. The launcher can be reinstalled from **Settings → General**.

## Demo data and your own bookmarks

On first run Bookmarker imports the bundled **synthetic demo dataset** (`data/demo-backup.pgsql`: 59 demo videos + 1 demo web link across 16 categories) so the app is immediately explorable. It contains no personal data.

To import your own legacy Django/PostgreSQL bookmark dump instead, do one of the following **before the first start** (or remove `~/.local/share/bookmarker-desktop/bookmarker.db` to start fresh):

- put your dump at `db.backup.pgsql` in the repository root (this filename is in `.gitignore`), or
- point to it explicitly: `BOOKMARKER_LEGACY_DUMP=/path/to/db.backup.pgsql ./bookmarker-desktop`.

You can also start with an empty library: set `BOOKMARKER_LEGACY_DUMP` to a non-existent path, or simply add bookmarks via paste / drag-and-drop / browser HTML import.

All app data is stored in `~/.local/share/bookmarker-desktop/` (`bookmarker.db`, `thumbnails/`, `backups/`). Set `BOOKMARKER_HOME=/some/dir` to use a different data directory (handy for testing or separate profiles).

### Optional YouTube API key

The default Save mode works without any API key. For optional features (comments, some automatic lookups), add a YouTube Data API key either in **Settings** or in an untracked `.env` file in the repository root:

```dotenv
YOUTUBE_API_KEY=your_key_here
```

The key is stored only on your computer. `BOOKMARKER_NO_ENV_KEY=1` makes the app ignore `.env` (used by the tests).

## Offline and testing modes

- `BOOKMARKER_OFFLINE=1` — disable all metadata/network fetches; everything already cached remains usable.
- `BOOKMARKER_DISABLE_MPRIS=1` — disable MPRIS integration.
- `BOOKMARKER_NO_ENV_KEY=1` — do not read `YOUTUBE_API_KEY` from `.env`.

## Tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s bookmarker_desktop/tests
```

93 tests cover the SQLite database and migrations, legacy/HTML import and export, JSON backup/restore, URL/media detection, chapter and subtitle parsing, quota bookkeeping, metadata/playability helpers, MPRIS helpers, desktop integration, the offscreen Qt GUI (layout, filters, dialogs, player controls, themes) and the `main.py` entry point.

## Project layout

```
bookmarker-desktop          executable launcher (re-execs a Python with PySide6)
main.py                     alternative entry point (same launcher)
requirements-desktop.txt    PySide6, requests, beautifulsoup4
data/demo-backup.pgsql      synthetic demo dataset (59 videos + 1 link, 16 categories)
bookmarker_desktop/
  app.py                    QApplication setup, first-run import
  db.py                     SQLite schema, queries, backups, quota, cache
  main_window.py            three-pane main window and collections
  widgets.py                cards, sidebar, thumbnail cache, flows
  detail_panel.py           detail pane with chapters, notes, timestamps
  player.py                 QtMultimedia video player and subtitles
  dialogs.py                add/edit/settings dialogs
  metadata.py               keyless YouTube/Open Graph metadata fetching
  worker.py                 background workers
  stream_proxy.py           local stream proxy for media playback
  importer.py               PostgreSQL dump + browser HTML import/export
  quota.py                  YouTube API quota presets and counters
  mpris.py / mpris_helper.py  optional MPRIS2 media controls
  desktop_integration.py    .desktop entry, icon and launcher installer
  theme.py                  themes, icons, application icon
  i18n.py                   Estonian and English strings
  urls.py                   URL/video/playlist/chapter parsing helpers
  assets/                   SVG icons
  tests/                    93 unit + offscreen GUI tests
```

## Privacy and disclaimer

Bookmarker Desktop is an independent local application. It is not affiliated with, endorsed by, or sponsored by YouTube, Google, Rumble or any other service whose links you choose to save. Metadata is fetched only when you add or refresh an item and is cached locally; nothing is sent anywhere else. Your bookmarks, notes, history and playback positions belong to you and stay on your machine.

## License

MIT — see [LICENSE](LICENSE).
