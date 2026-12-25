import os
import tempfile
import time
import unittest
from pathlib import Path

from immichdeck import steam

from .fake_steam import ACCOUNT, SHORTCUT_GAME, FakeSteam, utc


class SteamTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.fake = FakeSteam(self.home)
        self.set_zone("America/Chicago")

    def set_zone(self, zone):
        old = os.environ.get("TZ")
        os.environ["TZ"] = zone
        time.tzset()

        def restore():
            os.environ.pop("TZ") if old is None else os.environ.update(TZ=old)
            time.tzset()
        self.addCleanup(restore)

    def library(self):
        return steam.Library(steam.find_steam(self.home), ACCOUNT)

    def test_finds_each_kind_of_install(self):
        for place in (".steam/steam", ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
            with tempfile.TemporaryDirectory() as home:
                self.assertIsNone(steam.find_steam(Path(home)))
                Path(home, place, "userdata").mkdir(parents=True)
                self.assertEqual(steam.find_steam(Path(home)), Path(home, place).resolve())

    def test_screenshot_date_comes_from_steams_list(self):
        created = int(utc(2026, 11, 20, 3, 28, 26).timestamp())
        self.fake.screenshot("20200101000000_1.jpg", created=created)
        [shot] = self.library().screenshots()
        self.assertEqual(shot.taken.isoformat(), "2026-11-19T21:28:26-06:00")
        self.assertEqual((shot.warning, shot.filename), ("", "steam_570_20200101000000_1.jpg"))

    def test_screenshot_date_falls_back_to_its_name_then_the_file(self):
        self.fake.screenshot("20260701120000_1.jpg", created=None)
        self.fake.screenshot("holiday.jpg", created=None)
        self.fake.screenshot("20269999999999_1.jpg", created=None)
        for name in ("holiday.jpg", "20269999999999_1.jpg"):
            os.utime(self.fake.user / "760/remote/570/screenshots" / name, (1795000000, 1795000000))
        shots = {s.path.name: s for s in self.library().screenshots()}
        self.assertEqual(shots["20260701120000_1.jpg"].taken.isoformat(), "2026-07-01T12:00:00-05:00")
        self.assertEqual(shots["20260701120000_1.jpg"].warning, "")
        for name in ("holiday.jpg", "20269999999999_1.jpg"):
            self.assertEqual(shots[name].taken.timestamp(), 1795000000)
            self.assertIn("may be wrong", shots[name].warning)

    def test_oddly_named_screenshot_on_steams_list_needs_no_warning(self):
        self.fake.screenshot("holiday.jpg", created=1795000000)
        [shot] = self.library().screenshots()
        self.assertEqual((shot.taken.timestamp(), shot.warning), (1795000000, ""))

    def test_clip_date_is_utc_in_its_name(self):
        self.fake.write("gamerecordings/clips/clip_570_20261120_033846/video/a/session.mpd", "x")
        [clip] = self.library().clips()
        self.assertEqual(clip.taken.isoformat(), "2026-11-19T21:38:46-06:00")
        self.assertEqual(clip.filename, "steam_570_20261120_033846.mp4")

    def test_clip_without_an_index_is_left_out(self):
        self.fake.write("gamerecordings/clips/clip_570_20261120_033846/video/a/session.mpd", "x")
        self.fake.write("gamerecordings/clips/clip_570_20261120_033846/video/b/init-stream0.m4s", "x")
        self.fake.write("gamerecordings/video/bg_570_20261120_033846/session.mpd", "never saved as a clip")
        self.assertEqual(self.library().clips(), [])

    def test_custom_recordings_folder(self):
        self.fake.custom_folder(self.home / "my videos")
        self.fake.write(self.home / "my videos/clips/clip_570_20261120_033846/video/a/session.mpd", "x")
        self.assertEqual(len(self.library().clips()), 1)

    def test_game_names(self):
        library = self.library()
        self.assertEqual(library.game_name("570"), "Dota 2")
        self.assertEqual(library.game_name(SHORTCUT_GAME), "Fate/stay & <night>")
        self.assertEqual(library.game_name("620"), "Steam app 620")

    def test_uninstalled_games_get_their_name_from_steams_cache(self):
        self.fake.appinfo({400: "Portal", 620: "Portal 2"})
        self.assertEqual(self.library().game_name("620"), "Portal 2")
        self.assertEqual(self.library().game_name("730"), "Steam app 730")
        self.fake.appinfo({400: "Portal", 620: "Portal 2", 730: "Counter-Strike 2"})
        self.assertEqual(self.library().game_name("730"), "Counter-Strike 2")

    def test_damaged_steam_files_dont_stop_a_scan(self):
        self.fake.screenshot()
        for path in ("config/shortcuts.vdf", "760/screenshots.vdf", "config/localconfig.vdf",
                     self.fake.root / "appcache/appinfo.vdf"):
            self.fake.write(path, b"\x29\x44\x56\x07\x00\xff\x01")
        self.assertEqual(len(self.library().screenshots()), 1)
        self.assertEqual(self.library().game_name("620"), "Steam app 620")
