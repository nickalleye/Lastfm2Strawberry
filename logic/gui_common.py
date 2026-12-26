"""Shared helpers for the Lastfm2Strawberry GUI."""

import json
import os
import sys
import tkinter as tk
from datetime import datetime
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox

from logic.change_log import (
    application_directory,  # noqa: F401 - re-exported for callers
    format_unix_time,
    load_settings,
    save_settings,
)
from logic.converter import normalize_pasted_text
from logic.scrobble_db import (
    add_manual_scrobbles,
    backfill_albums,
    build_album_lookup,
    get_latest_scrobble,
    import_lastfm_json,
)
from logic.sync_strawberry import sync_strawberry

# json_path -> ((mtime_ns, size), result_text)
_latest_json_cache = {}
# db_path -> ((mtime_ns, size), result_text)
_latest_db_cache = {}


def _append_log(output_box, message):
    """Append a message as a new line in the log text box."""
    if output_box.get("end-2c", "end-1c") != "\n":
        output_box.insert(tk.END, "\n")
    output_box.insert(tk.END, message + "\n")
    output_box.see(tk.END)


def application_resource_path(filename):
    resource_root = getattr(
        sys,
        "_MEIPASS",
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    return os.path.join(resource_root, "assets", filename)


def set_window_icon(root, png_name=None, ico_name=None):
    """Set the window icon cross-platform; do nothing on unsupported setups."""
    try:
        if png_name:
            photo_path = application_resource_path(png_name)
            if os.path.isfile(photo_path):
                icon = tk.PhotoImage(file=photo_path)
                root.iconphoto(True, icon)
                # keep a reference so the image is not garbage-collected
                root._icon_image = icon
                return
        if ico_name and os.name == "nt":
            root.iconbitmap(application_resource_path(ico_name))
    except Exception:  # noqa: BLE001, S110 - icon is optional
        pass


def default_strawberry_db_path(
    home=None, environ=None, platform_name=None
):
    """Return a sensible default path to Strawberry's ``strawberry.db``.

    The home directory and environment come from the current user, so the
    result contains no hardcoded username. Candidate locations cover Flatpak,
    native Linux installs and Windows/macOS; the first existing file wins.
    When none exists, the first candidate is returned so the user can still
    browse to the right file.
    """
    home_path = home or os.path.expanduser("~")
    environment = os.environ if environ is None else environ
    system_name = platform_name or sys.platform
    data_dir = environment.get("XDG_DATA_HOME") or os.path.join(
        home_path, ".local", "share"
    )
    flatpak_db = os.path.join(
        home_path,
        ".var",
        "app",
        "org.strawberrymusicplayer.strawberry",
        "data",
        "strawberry",
        "strawberry",
        "strawberry.db",
    )
    native_db = os.path.join(
        data_dir, "strawberry", "strawberry", "strawberry.db"
    )
    if system_name.startswith("win"):
        app_data = environment.get("APPDATA") or os.path.join(
            home_path, "AppData", "Roaming"
        )
        platform_db = os.path.join(
            app_data, "Strawberry", "strawberry", "strawberry.db"
        )
    elif system_name == "darwin":
        platform_db = os.path.join(
            home_path,
            "Library",
            "Application Support",
            "Strawberry",
            "strawberry",
            "strawberry.db",
        )
    else:
        platform_db = native_db
    candidates = [flatpak_db, native_db]
    if platform_db not in candidates:
        candidates.append(platform_db)
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.normpath(candidate)
    return os.path.normpath(candidates[0])


STRAWBERRY_PATH_SETTING = "strawberry_db_path"


def initial_strawberry_db_path():
    """Use the last picked Strawberry DB, else auto-detect a default."""
    saved = load_settings().get(STRAWBERRY_PATH_SETTING)
    if isinstance(saved, str) and saved.strip():
        return saved
    return default_strawberry_db_path()


def remember_strawberry_db_path(path):
    if path and path.strip():
        save_settings({STRAWBERRY_PATH_SETTING: path.strip()})


def browse_for_file(variable, title, filetypes):
    path = filedialog.askopenfilename(
        title=title,
        filetypes=filetypes
    )
    if path:
        variable.set(os.path.normpath(path))


def handle_ctrl_keys(event):
    if event.state & 0x4:
        keysym = event.keysym.lower()
        if keysym == "c":
            event.widget.event_generate("<<Copy>>")
            return "break"
        elif keysym == "v":
            event.widget.event_generate("<<Paste>>")
            return "break"
        elif keysym == "z":
            event.widget.event_generate("<<Undo>>")
            return "break"


def show_context_menu(event):
    widget = event.widget
    menu = tk.Menu(widget, tearoff=0)
    menu.add_command(
        label="Cut",
        command=lambda: widget.event_generate("<<Cut>>")
    )
    menu.add_command(
        label="Copy",
        command=lambda: widget.event_generate("<<Copy>>")
    )
    menu.add_command(
        label="Paste",
        command=lambda: widget.event_generate("<<Paste>>")
    )
    menu.add_separator()
    menu.add_command(
        label="Select All",
        command=lambda: widget.event_generate("<<SelectAll>>")
    )
    menu.tk_popup(event.x_root, event.y_root)
    return "break"


def format_local_time(unix_ts):
    return format_unix_time(int(unix_ts))


def get_latest_json_entry(json_path):
    if not json_path or not os.path.isfile(json_path):
        return "No Last.fm JSON selected."

    try:
        stat = os.stat(json_path)
        cache_key = (stat.st_mtime_ns, stat.st_size)
        cached = _latest_json_cache.get(json_path)
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            result = "Invalid JSON format."
        else:
            latest = None
            latest_uts = None
            fallback = None
            for group in data:
                if not (
                    isinstance(group, dict)
                    and isinstance(group.get("track"), list)
                ):
                    continue
                for track in group["track"]:
                    if not (
                        isinstance(track, dict)
                        and isinstance(track.get("date"), dict)
                        and track.get("name")
                    ):
                        continue
                    if fallback is None:
                        fallback = track
                    try:
                        uts = int(track["date"]["uts"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if latest_uts is None or uts > latest_uts:
                        latest_uts = uts
                        latest = track

            chosen = latest if latest is not None else fallback
            if chosen is None:
                result = "No dated tracks found in JSON."
            else:
                artist_field = chosen.get("artist", "")
                if isinstance(artist_field, dict):
                    artist = artist_field.get("#text", "")
                elif isinstance(artist_field, str):
                    artist = artist_field
                else:
                    artist = ""
                title = chosen.get("name", "")
                if latest_uts is not None:
                    date_text = format_local_time(latest_uts)
                else:
                    date_text = chosen["date"].get("#text", "")
                track_info = " - ".join(v for v in (artist, title) if v)
                result = f"Latest entry (json): {track_info} | {date_text}"

        _latest_json_cache[json_path] = (cache_key, result)
        return result

    except Exception as e:  # noqa: BLE001 - return the read error to the UI
        return f"Error reading JSON: {e}"


def get_latest_scrobble_db_entry(db_path):
    if not db_path or not os.path.isfile(db_path):
        return "No Scrobble database selected."

    try:
        stat = os.stat(db_path)
        cache_key = (stat.st_mtime_ns, stat.st_size)
        cached = _latest_db_cache.get(db_path)
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        latest = get_latest_scrobble(db_path)
        if latest is None:
            result = "No scrobbles found in scrobble DB."
        else:
            friendly_time = format_local_time(latest["uts"])
            track_info = " - ".join(
                v for v in (latest["artist"], latest["title"]) if v
            )
            result = (
                f"Latest entry (local DB): {track_info} | {friendly_time}"
            )

        _latest_db_cache[db_path] = (cache_key, result)
        return result

    except Exception as e:  # noqa: BLE001 - return the read error to the UI
        return f"Error reading scrobble DB: {e}"


def normalize_pasted_text_ui(
    input_box,
    output_box,
    db_path_variable=None,
    strawberry_variable=None,
):
    pasted_text = input_box.get("1.0", "end-1c")
    if not pasted_text.strip():
        _append_log(output_box, "Paste scrobbles into the text box first.")
        return
    album_lookup = None
    db_value = db_path_variable.get().strip() if db_path_variable else ""
    strawberry_value = (
        strawberry_variable.get().strip() if strawberry_variable else ""
    )
    if db_value or strawberry_value:
        album_lookup = build_album_lookup(
            db_path=db_value or None,
            strawberry_db_path=strawberry_value or None,
        )
    try:
        normalized = normalize_pasted_text(
            pasted_text, album_lookup=album_lookup
        )
    except ValueError as error:
        _append_log(output_box, f"Could not normalize text:\n{error}")
        return
    input_box.delete("1.0", tk.END)
    input_box.insert("1.0", normalized)
    count = len(normalized.splitlines())
    _append_log(output_box, f"Normalized {count} scrobble(s).")


def backfill_albums_ui(
    root, output_box, buttons, db_path_variable,
    strawberry_variable=None,
):
    db_value = db_path_variable.get().strip()
    if not db_value:
        _append_log(output_box, "Select a Scrobble database path first.")
        return
    strawberry_value = (
        strawberry_variable.get().strip() if strawberry_variable else ""
    )

    _append_log(output_box, "Backfilling albums...")
    run_background_task(
        root,
        output_box,
        buttons,
        lambda report: backfill_albums(
            db_value,
            strawberry_db_path=strawberry_value or None,
            progress_callback=report,
        ),
        "Album backfill failed",
        success_message=lambda result: (
            f"✅ Albums filled in {result.get('filled', 0):,} of "
            f"{result.get('empty', 0):,} scrobbles without one.\n"
            + (
                f"Log: {result['log']}" if result.get("log") else ""
            )
        ),
    )


def add_pasted_scrobbles_ui(
    root, input_box, output_box, buttons, db_path_variable,
    strawberry_variable=None,
):
    pasted_text = input_box.get("1.0", "end-1c")
    if not pasted_text.strip():
        _append_log(output_box, "Paste scrobbles into the text box first.")
        return

    db_value = db_path_variable.get().strip()
    if not db_value:
        _append_log(output_box, "Select a Scrobble database path first.")
        return

    if strawberry_variable is None:
        run_background_task(
            root,
            output_box,
            buttons,
            lambda report: add_manual_scrobbles(
                db_value, pasted_text, progress_callback=report
            ),
            "Could not add scrobbles",
            success_message=lambda result: (
                f"Added {result['inserted']:,} scrobbles "
                f"({result['skipped']:,} already present).\n"
                f"Database: {os.path.normpath(db_value)}\n"
                + (
                    f"Log: {result['log']}" if result.get("log") else ""
                )
            ),
        )
        return

    run_local_then_strawberry_flow(
        root,
        output_box,
        buttons,
        db_path_variable,
        strawberry_variable,
        "Add pasted tracks",
        lambda report: add_manual_scrobbles(
            db_value, pasted_text, progress_callback=report
        ),
    )


def run_background_task(
    root,
    output_box,
    buttons,
    task,
    error_title,
    success_message=None
):
    """Run task(report) in a worker thread and stream its log into output_box.

    All action buttons are disabled while the task runs and re-enabled once
    it finishes. ``success_message(result)`` is optional and may return a
    line to append after a successful run.
    """
    messages = Queue()

    def report(message):
        messages.put(("log", message))

    def run():
        try:
            result = task(report)
            messages.put(("result", result))
        except Exception as error:  # noqa: BLE001 - worker boundary: forward to the UI thread
            messages.put(("error", str(error)))
        finally:
            messages.put(("finished", None))

    def set_buttons(state):
        for button in buttons:
            button.config(state=state)

    set_buttons(tk.DISABLED)
    Thread(target=run).start()
    failed = False
    result = None

    def update_output():
        nonlocal failed, result

        try:
            while True:
                message_type, message = messages.get_nowait()

                if message_type == "log":
                    follow_output = output_box.yview()[1] >= 0.999
                    output_box.insert(tk.END, message + "\n")
                    if follow_output:
                        output_box.see(tk.END)
                elif message_type == "result":
                    result = message
                elif message_type == "error":
                    failed = True
                    output_box.insert(
                        tk.END,
                        f"\n❌ {error_title}:\n{message}"
                    )
                elif message_type == "finished":
                    if not failed and success_message is not None:
                        message_text = success_message(result)
                        if message_text:
                            output_box.insert(tk.END, "\n" + message_text)
                    set_buttons(tk.NORMAL)
                    output_box.see(tk.END)
                    return
        except Empty:
            pass

        root.after(100, update_output)

    root.after(100, update_output)


def _confirm_older_conversion(
    root, source_uts, target_uts, target_name, target_label
):
    """Ask before overwriting a player that is newer than the local DB.

    Returns ``True`` when the user proceeds (or there is nothing to warn
    about), ``False`` when the decision is cancelled.
    """
    if not (
        source_uts is not None
        and target_uts is not None
        and target_uts > source_uts
    ):
        return True
    source_time = datetime.fromtimestamp(source_uts).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    target_time = datetime.fromtimestamp(target_uts).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    return messagebox.askyesno(
        "Confirm conversion",
        f"The {target_name} has a newer play than the local DB.\n\n"
        f"Local DB latest: {source_time}\n"
        f"{target_label} latest: {target_time}\n\n"
        "Syncing may overwrite newer player data with older data.\n"
        "Continue anyway?",
        default=messagebox.NO,
        parent=root,
    )


def run_local_then_strawberry_flow(
    root,
    output_box,
    buttons,
    scrobble_db_variable,
    strawberry_variable,
    step_label,
    step_task,
):
    """Write to the local scrobble DB, then push the result to Strawberry.

    The local DB is an implementation detail: every mutating action (JSON
    import, manually pasted tracks) updates ``scrobbles.db`` first and then
    syncs it into Strawberry's database, in one background task.

    Validation and the "player is newer" warning happen before anything is
    written, so a cancelled or failed sync never leaves the local DB
    updated without a matching Strawberry write. ``step_task(report)``
    performs the local-DB step and returns its result dict.
    """
    scrobble_db_value = scrobble_db_variable.get().strip()
    strawberry_value = strawberry_variable.get().strip()
    if not scrobble_db_value:
        output_box.delete("1.0", tk.END)
        output_box.insert(tk.END, "Select a Scrobble database path first.")
        return
    if not strawberry_value:
        output_box.delete("1.0", tk.END)
        output_box.insert(
            tk.END, "Select a valid Strawberry database first."
        )
        return
    if not os.path.isfile(strawberry_value):
        output_box.delete("1.0", tk.END)
        output_box.insert(
            tk.END,
            "Strawberry database not found.\n"
            f"Path: {os.path.normpath(strawberry_value)}",
        )
        return
    remember_strawberry_db_path(strawberry_value)

    try:
        source_latest = get_latest_scrobble(scrobble_db_value)
        source_uts = source_latest["uts"] if source_latest else None
        target_uts = _latest_strawberry_play(strawberry_value)
    except Exception:  # noqa: BLE001 - UI boundary: show no timestamps instead of crashing
        source_uts = None
        target_uts = None

    if not _confirm_older_conversion(
        root, source_uts, target_uts, "Strawberry database", "Strawberry DB"
    ):
        output_box.delete("1.0", tk.END)
        output_box.insert(
            tk.END,
            "Cancelled: the local DB is older than the Strawberry database.",
        )
        return

    output_box.delete("1.0", tk.END)
    output_box.insert(
        tk.END,
        f"{step_label} -> local DB -> Strawberry\n\n"
        f"[1/2] {step_label} -> local DB\n",
    )

    def chained_task(report):
        local_result = step_task(report)
        report("")
        report(f"[2/2] Local DB -> Strawberry ({strawberry_value})")
        sync_result = sync_strawberry(
            scrobble_db_path=scrobble_db_value,
            strawberry_db_path=strawberry_value,
            progress_callback=report,
        )
        return {
            "local": local_result,
            "strawberry": sync_result,
        }

    run_background_task(
        root,
        output_box,
        buttons,
        chained_task,
        "Import failed",
        success_message=_local_then_strawberry_summary,
    )


def _latest_strawberry_play(strawberry_db_path):
    """Return the newest lastplayed timestamp in Strawberry's database."""
    import sqlite3

    conn = sqlite3.connect(strawberry_db_path)
    try:
        row = conn.execute(
            "SELECT MAX(lastplayed) FROM songs WHERE lastplayed > 0"
        ).fetchone()
    finally:
        conn.close()
    if not row or row[0] is None:
        return None
    return int(row[0])


def _local_then_strawberry_summary(result):
    local = result.get("local") or {}
    strawberry = result.get("strawberry") or {}
    lines = ["✅ Done."]
    local_parts = [f"new {local.get('inserted', 0):,}"]
    if "overwritten" in local:
        local_parts.append(f"updated {local.get('overwritten', 0):,}")
    local_parts.append(f"unchanged {local.get('skipped', 0):,}")
    lines.append("  Local DB: " + ", ".join(local_parts) + ".")
    updated = strawberry.get("updated", 0)
    if updated:
        lines.append(
            f"  Strawberry: {updated:,} tracks updated."
        )
    else:
        lines.append(
            "  Strawberry: nothing to update (already in sync)."
        )
    return "\n".join(lines) + "\n"


def run_import_json_flow(
    root,
    output_box,
    buttons,
    source_variable,
    target_variable,
    strawberry_variable=None,
):
    """Import the Last.fm JSON into the local DB, then sync Strawberry."""
    source_path = source_variable.get().strip()
    db_value = target_variable.get().strip()
    if not source_path or not os.path.isfile(source_path):
        output_box.delete("1.0", tk.END)
        output_box.insert(tk.END, "Select a valid Last.fm JSON file first.")
        return
    if not db_value:
        output_box.delete("1.0", tk.END)
        output_box.insert(tk.END, "Select a Scrobble database path first.")
        return

    if strawberry_variable is None:
        output_box.delete("1.0", tk.END)
        output_box.insert(tk.END, "Starting JSON import...\n\n")
        run_background_task(
            root,
            output_box,
            buttons,
            lambda report: import_lastfm_json(
                source_path, db_value, progress_callback=report
            ),
            "JSON import failed",
            success_message=lambda result: (
                f"✅ Import finished.\n"
                f"New: {result.get('inserted', 0):,}, "
                f"updated: {result.get('overwritten', 0):,}, "
                f"unchanged: {result.get('skipped', 0):,}.\n"
                f"Database: {os.path.normpath(db_value)}\n"
            ),
        )
        return

    run_local_then_strawberry_flow(
        root,
        output_box,
        buttons,
        target_variable,
        strawberry_variable,
        "Import JSON",
        lambda report: import_lastfm_json(
            source_path, db_value, progress_callback=report
        ),
    )


def run_player_sync_flow(
    root,
    output_box,
    buttons,
    scrobble_db_variable,
    player_sources,
    progress_label,
    merge_function,
    merge_args,
):
    """Shared implementation of the player sync button handler.

    ``player_sources`` is a list of ``(variable, missing_message)`` pairs
    that must all be set to existing files. ``merge_args()`` returns the
    positional arguments (after the scrobble database path) for
    ``merge_function(*args, progress_callback=...)``. ``progress_label``
    is used in the log line.
    """
    scrobble_db_value = scrobble_db_variable.get().strip()
    if not scrobble_db_value:
        output_box.delete("1.0", tk.END)
        output_box.insert(tk.END, "Select a Scrobble database path first.")
        return
    for variable, missing_message in player_sources:
        value = variable.get().strip()
        if not value or not os.path.isfile(value):
            output_box.delete("1.0", tk.END)
            output_box.insert(tk.END, missing_message)
            return

    merge_arguments = merge_args()
    for value in merge_arguments[:1]:
        if isinstance(value, str):
            remember_strawberry_db_path(value)
    output_box.delete("1.0", tk.END)
    output_box.insert(tk.END, f"Reading {progress_label} statistics...\n\n")
    run_background_task(
        root,
        output_box,
        buttons,
        lambda report: merge_function(
            scrobble_db_value,
            *merge_arguments,
            progress_callback=report,
        ),
        "Player sync failed",
        success_message=lambda result: (
            f"✅ Player statistics updated "
            f"({result.get('updated', 0):,} tracks).\n"
        ),
    )
