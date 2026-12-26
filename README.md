# Running Lastfm2Strawberry on Linux

Tested on Linux Mint (Cinnamon), Python 3.x, GTK-based DE.

## 1. Prerequisites

- `python3` + `python3-venv`
- `python3-tk` (tkinter is NOT installed by default on most Debian/Ubuntu/Mint setups)

```bash
sudo apt update
sudo apt install python3-tk python3-venv
```

Verify tkinter is importable:

```bash
python3 -c "import tkinter; print(tkinter.TkVersion)"
```

## 2. Clone and set up the venv

```bash
git clone https://github.com/nickalleye/Lastfm2Strawberry.git
cd Lastfm2Strawberry

python3 -m venv .venv
source .venv/bin/activate
python3 -c "import tkinter; print(tkinter.TkVersion)"   # must print 8.6 (or similar)
```
No pip install is needed — the project only uses the Python standard library + tkinter.

## 3. Run it

```bash
python3 Lastfm2Strawberry.py
```

Expected: the GUI opens. Workflow fully functional.

Scrobbles are stored in a local SQLite database (`scrobbles.db`, in the `userdata/` folder by default):

1. **Import from JSON** - import the raw Last.fm JSON export (each scrobble gets an id, timestamps stay in UTC; re-importing is idempotent and overwrites matching manual entries). The import is written to `scrobbles.db` and then synced into Strawberry's SQLite database in one step.
2. **Add manually** / **Add pasted tracks** (optional) - paste tracks from Last.fm into the same local database; they are then synced into Strawberry.
3. **Sync from Strawberry** (optional) - pull only the newest `playcount` and `lastplayed` values from Strawberry's database.

Other UI conveniences: `Ctrl+Z` undoes typing/pasting in the text boxes, right-clicking opens a context menu (a left-click outside closes it), starting a conversion collapses the manual panel so the log is visible, and `Revert` undoes changes made during the current session.

Verify the database:

```bash
sqlite3 userdata/scrobbles.db "SELECT COUNT(*) FROM scrobbles;"
```

Sanity-check that artist / album / track fields survived and non-ASCII (Cyrillic, emoji, etc.) is intact.

## 4. Desktop launcher (optional)

Create `~/.local/share/applications/lastfm2strawberry.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Lastfm2Strawberry
Comment=Last.fm scrobbles -> Strawberry
Exec="/absolute/path/to/Lastfm2Strawberry/.venv/bin/python" "/absolute/path/to/Lastfm2Strawberry/Lastfm2Strawberry.py"
Path=/absolute/path/to/Lastfm2Strawberry
Icon=/absolute/path/to/Lastfm2Strawberry/assets/Lastfm2Strawberry.png
Terminal=false
Categories=Utility;AudioVideo;
```

**Important:** paths containing spaces must be wrapped in double quotes inside `Exec=.` Escaping spaces with a backslash (`\ `) is not valid freedesktop syntax and silently fails to launch. In `Path=` and `Icon=`, spaces are fine unquoted.

Then:

```bash
chmod +x ~/.local/share/applications/lastfm2strawberry.desktop
update-desktop-database ~/.local/share/applications
```
The app should now appear in your application menu. If it doesn't launch, debug with:

```bash
gtk-launch lastfm2strawberry.desktop
```

# TL;DR

```bash
sudo apt install python3-tk python3-venv
git clone https://github.com/nickalleye/Lastfm2Strawberry.git && cd Lastfm2Strawberry
python3 -m venv .venv && source .venv/bin/activate
python3 Lastfm2Strawberry.py
```

For a menu entry, see section 4 — quote paths with spaces in Exec=, don't backslash-escape them.
