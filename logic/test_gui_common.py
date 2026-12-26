import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from logic.gui_common import default_strawberry_db_path


class DefaultStrawberryDbPathTests(unittest.TestCase):
    def test_finds_flatpak_database_first(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            flatpak_db = (
                home
                / ".var"
                / "app"
                / "org.strawberrymusicplayer.strawberry"
                / "data"
                / "strawberry"
                / "strawberry"
                / "strawberry.db"
            )
            flatpak_db.parent.mkdir(parents=True)
            flatpak_db.write_bytes(b"db")
            native_db = (
                home / ".local" / "share" / "strawberry" / "strawberry"
                / "strawberry.db"
            )
            native_db.parent.mkdir(parents=True)
            native_db.write_bytes(b"db")

            self.assertEqual(
                default_strawberry_db_path(
                    home=str(home), environ={}, platform_name="linux"
                ),
                os.path.normpath(flatpak_db),
            )

    def test_falls_back_to_native_database(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            native_db = (
                home / ".local" / "share" / "strawberry" / "strawberry"
                / "strawberry.db"
            )
            native_db.parent.mkdir(parents=True)
            native_db.write_bytes(b"db")

            self.assertEqual(
                default_strawberry_db_path(
                    home=str(home), environ={}, platform_name="linux"
                ),
                os.path.normpath(native_db),
            )

    def test_respects_xdg_data_home(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            custom_data = root / "custom_data"
            native_db = (
                custom_data / "strawberry" / "strawberry" / "strawberry.db"
            )
            native_db.parent.mkdir(parents=True)
            native_db.write_bytes(b"db")

            self.assertEqual(
                default_strawberry_db_path(
                    home=str(root / "home"),
                    environ={"XDG_DATA_HOME": str(custom_data)},
                    platform_name="linux",
                ),
                os.path.normpath(native_db),
            )

    def test_uses_appdata_on_windows(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app_data = root / "AppData" / "Roaming"
            platform_db = (
                app_data / "Strawberry" / "strawberry" / "strawberry.db"
            )
            platform_db.parent.mkdir(parents=True)
            platform_db.write_bytes(b"db")

            self.assertEqual(
                default_strawberry_db_path(
                    home=str(root),
                    environ={"APPDATA": str(app_data)},
                    platform_name="win32",
                ),
                os.path.normpath(platform_db),
            )

    def test_returns_first_candidate_when_nothing_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = (
                Path(directory) / ".var" / "app"
                / "org.strawberrymusicplayer.strawberry" / "data"
                / "strawberry" / "strawberry" / "strawberry.db"
            )
            self.assertEqual(
                default_strawberry_db_path(
                    home=directory, environ={}, platform_name="linux"
                ),
                os.path.normpath(expected),
            )

    def test_path_is_independent_of_username(self):
        with tempfile.TemporaryDirectory() as directory:
            first = default_strawberry_db_path(
                home=os.path.join(directory, "alice"),
                environ={},
                platform_name="linux",
            )
            second = default_strawberry_db_path(
                home=os.path.join(directory, "bob"),
                environ={},
                platform_name="linux",
            )
            self.assertEqual(
                first.removeprefix(os.path.join(directory, "alice")),
                second.removeprefix(os.path.join(directory, "bob")),
            )


if __name__ == "__main__":
    unittest.main()
