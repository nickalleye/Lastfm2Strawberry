import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from logic.change_log import (
    HISTORY_DIRECTORY_ENV,
    LOGS_DIRECTORY_ENV,
    SETTINGS_ENV,
    format_unix_time,
    load_settings,
    save_settings,
)
from logic.scrobble_db import (
    add_manual_scrobbles,
    import_lastfm_json,
    merge_strawberry_stats,
)
from logic.sync_strawberry import sync_strawberry

NL = chr(10)

MANUAL_LOG_PATTERN = r"^scrobbles_manual_log_[0-9]{8}_[0-9]{6}[.]txt$"
IMPORT_LOG_PATTERN = r"^scrobbles_import_log_[0-9]{8}_[0-9]{6}[.]txt$"
STRAWBERRY_PLAYER_LOG_PATTERN = (
    r"^scrobbles_strawberry_sync_log_[0-9]{8}_[0-9]{6}[.]txt$"
)
STRAWBERRY_DB_LOG_PATTERN = r"^strawberry_sync_log_[0-9]{8}_[0-9]{6}[.]txt$"


class ChangeLogTests(unittest.TestCase):
    def setUp(self):
        self._previous_logs_dir = os.environ.get(LOGS_DIRECTORY_ENV)
        self._previous_history_dir = os.environ.get(HISTORY_DIRECTORY_ENV)
        self._logs_directory = tempfile.TemporaryDirectory()
        os.environ[LOGS_DIRECTORY_ENV] = self._logs_directory.name
        self._history_directory = tempfile.TemporaryDirectory()
        os.environ[HISTORY_DIRECTORY_ENV] = self._history_directory.name

    def tearDown(self):
        if self._previous_logs_dir is None:
            os.environ.pop(LOGS_DIRECTORY_ENV, None)
        else:
            os.environ[LOGS_DIRECTORY_ENV] = self._previous_logs_dir
        if self._previous_history_dir is None:
            os.environ.pop(HISTORY_DIRECTORY_ENV, None)
        else:
            os.environ[HISTORY_DIRECTORY_ENV] = self._previous_history_dir
        self._logs_directory.cleanup()
        self._history_directory.cleanup()

    def test_manual_scrobbles_log_lists_inserted_tracks(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "scrobbles.db"
            result = add_manual_scrobbles(
                db_path,
                "Tune | Band | Record | 2026-12-11T13:15:00Z",
            )
            log_path = Path(result["log"])
            self.assertRegex(log_path.name, MANUAL_LOG_PATTERN)
            log_text = log_path.read_text(encoding="utf-8")
            played_at = format_unix_time(
                int(datetime(2026, 12, 11, 13, 15, tzinfo=UTC).timestamp())
            )
            self.assertEqual(result["inserted"], 1)
            self.assertIn("Inserted scrobbles:", log_text)
            self.assertIn(
                f"1 - Band - Tune (Record) | {played_at}",
                log_text,
            )

    def test_import_json_log_lists_inserted_and_overwritten_scrobbles(self):
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            db_path = directory_path / "scrobbles.db"
            export_path = directory_path / "export.json"
            uts = int(
                datetime(2026, 12, 11, 13, 15, tzinfo=UTC).timestamp()
            )
            add_manual_scrobbles(
                db_path,
                "Tune | Band | Record | 2026-12-11T13:15:00Z",
            )
            export_path.write_text(
                json.dumps([{
                    "track": [
                        {
                            "artist": {"#text": "Band"},
                            "album": {"#text": "Record"},
                            "name": "Tune",
                            "date": {"uts": str(uts)},
                        },
                        {
                            "artist": {"#text": "Other"},
                            "album": {"#text": "Record"},
                            "name": "Song",
                            "date": {"uts": "1796995000"},
                        },
                    ],
                }]),
                encoding="utf-8",
            )
            result = import_lastfm_json(export_path, db_path)
            log_path = Path(result["log"])
            self.assertRegex(log_path.name, IMPORT_LOG_PATTERN)
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("New scrobbles inserted: 1", log_text)
            self.assertIn("Manual scrobbles overwritten: 1", log_text)
            self.assertIn("Inserted scrobbles:", log_text)
            self.assertIn("Overwritten manual scrobbles:", log_text)
            self.assertIn(
                f"1 - Band - Tune (Record) | {format_unix_time(uts)}",
                log_text,
            )
            self.assertIn("Other - Song (Record)", log_text)

    def test_strawberry_player_sync_log_lists_added_track(self):
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            db_path = directory_path / "scrobbles.db"
            strawberry_path = directory_path / "strawberry.db"
            strawberry = sqlite3.connect(strawberry_path)
            try:
                strawberry.execute(
                    "CREATE TABLE songs ("
                    "artist TEXT, album TEXT, title TEXT, "
                    "playcount INTEGER, lastplayed INTEGER)"
                )
                strawberry.execute(
                    "INSERT INTO songs VALUES (?, ?, ?, ?, ?)",
                    ("Band", "Record", "Tune", 5, 1796998000),
                )
                strawberry.commit()
            finally:
                strawberry.close()
            result = merge_strawberry_stats(db_path, strawberry_path)
            log_path = Path(result["log"])
            self.assertRegex(log_path.name, STRAWBERRY_PLAYER_LOG_PATTERN)
            log_text = log_path.read_text(encoding="utf-8")
            self.assertEqual(result["added"], 1)
            self.assertIn("Added tracks:", log_text)
            self.assertIn(
                "1 - Band - Tune (Record): playcount 5, lastplayed "
                f"{format_unix_time(1796998000)}",
                log_text,
            )

    def test_strawberry_db_sync_log_lists_updated_tracks(self):
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            scrobble_db_path = directory_path / "scrobbles.db"
            strawberry_path = directory_path / "strawberry.db"
            add_manual_scrobbles(
                scrobble_db_path,
                "Tune | Band | Record | 2026-12-11T13:15:00Z",
            )
            strawberry = sqlite3.connect(strawberry_path)
            try:
                strawberry.execute(
                    "CREATE TABLE songs ("
                    "ROWID INTEGER PRIMARY KEY, artist TEXT, album TEXT, "
                    "title TEXT, playcount INTEGER, lastplayed INTEGER)"
                )
                strawberry.execute(
                    "INSERT INTO songs (artist, album, title, playcount, "
                    "lastplayed) VALUES (?, ?, ?, ?, ?)",
                    ("Band", "Record", "Tune", 0, -1),
                )
                strawberry.commit()
            finally:
                strawberry.close()
            result = sync_strawberry(
                scrobble_db_path,
                strawberry_path,
                backup_dir=directory_path / "backups",
            )
            log_path = Path(result["log"])
            self.assertRegex(log_path.name, STRAWBERRY_DB_LOG_PATTERN)
            log_text = log_path.read_text(encoding="utf-8")
            self.assertEqual(result["updated"], 1)
            self.assertIn("Updated tracks:", log_text)
            self.assertIn(
                "1 - Band - Tune: playcount 0 -> 1, lastplayed never -> ",
                log_text,
            )


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self._previous = os.environ.get(SETTINGS_ENV)
        self._directory = tempfile.TemporaryDirectory()
        self.settings_file = Path(self._directory.name) / "settings.json"
        os.environ[SETTINGS_ENV] = str(self.settings_file)

    def tearDown(self):
        if self._previous is None:
            os.environ.pop(SETTINGS_ENV, None)
        else:
            os.environ[SETTINGS_ENV] = self._previous
        self._directory.cleanup()

    def test_round_trip_preserves_previous_keys(self):
        save_settings({"strawberry_db_path": "/tmp/a.db"})
        save_settings({"other": 1})
        self.assertEqual(
            load_settings(),
            {"strawberry_db_path": "/tmp/a.db", "other": 1},
        )

    def test_invalid_file_falls_back_to_empty_dict(self):
        self.settings_file.write_text("not json", encoding="utf-8")
        self.assertEqual(load_settings(), {})

    def test_non_dict_json_falls_back_to_empty_dict(self):
        self.settings_file.write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(load_settings(), {})

    def test_missing_file_returns_empty_dict(self):
        self.assertEqual(load_settings(), {})

