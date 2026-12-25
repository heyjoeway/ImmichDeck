import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from immichdeck import media, steam

from .fake_steam import ACCOUNT, SHORTCUT_GAME, FakeSteam, utc


class SidecarTest(unittest.TestCase):
    def test_date_tag_and_description(self):
        item = steam.Item("screenshot", Path("a.jpg"), "1", utc(2026, 11, 20, 3, 28, 26), "Fate/stay & <night>\x07")
        root = ET.fromstring(media.sidecar(item).split("?>", 1)[1].rsplit("<?", 1)[0])
        text = [e.text for e in root.iter("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li")]
        self.assertEqual(text, ["Fate/stay & <night>", "Fate/stay & <night>", "Steam/Fate-stay & <night>"])
        self.assertIn('exif:DateTimeOriginal="2026-11-20T03:28:26+00:00"', media.sidecar(item))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg isn't installed")
class ClipTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.fake = FakeSteam(self.home)
        self.work = self.home / "work"

    def make(self, check=lambda: None):
        shutil.rmtree(self.work, ignore_errors=True)
        self.work.mkdir()
        [clip] = steam.Library(self.fake.root, ACCOUNT).clips()
        return media.make_mp4(clip, self.work, check)

    def probe(self, path):
        streams = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries",
                                  "stream=codec_type,nb_read_packets", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, check=True).stdout.split()
        return dict(line.split(",") for line in streams)

    def test_makes_the_same_file_every_time(self):
        self.fake.clip(game=SHORTCUT_GAME)
        first, second = media.sha1(self.make()), media.sha1(self.make())
        self.assertEqual(first, second)
        self.assertNotIn(b"Lavf", self.make().read_bytes())  # ffmpeg's version, which updates would change
        self.assertEqual(self.probe(self.make())["video"], "360")

    def test_joins_sessions(self):
        self.fake.clip(sessions=2)
        self.assertEqual(self.probe(self.make())["video"], "720")

    def assert_damaged(self, message):
        with self.assertRaisesRegex(media.MediaError, message):
            self.make()

    def test_missing_piece_in_the_middle(self):
        self.fake.clip()
        next(self.fake.user.rglob("chunk-stream0-00002.m4s")).unlink()
        self.assert_damaged("damaged: part of the recording is missing")

    def test_missing_pieces_at_the_end_of_one_stream(self):
        self.fake.clip()
        for n in (3, 4):
            next(self.fake.user.rglob(f"chunk-stream1-0000{n}.m4s")).unlink()
        self.assert_damaged("damaged: part of the recording is missing")

    def test_piece_that_was_cut_off(self):
        self.fake.clip()
        piece = next(self.fake.user.rglob("chunk-stream0-00004.m4s"))
        piece.write_bytes(piece.read_bytes()[:-100])
        self.assert_damaged("damaged: part of the recording is cut off")

    def test_not_enough_space(self):
        self.fake.clip()
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1000)):
            self.assert_damaged("needs .* GB of free space")

    def test_no_ffmpeg(self):
        self.fake.clip()
        with mock.patch("shutil.which", return_value=None):
            self.assert_damaged("ffmpeg isn't installed")

    def test_deckys_libraries_are_kept_away_from_ffmpeg(self):
        self.fake.clip()
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/tmp/decky", "LD_LIBRARY_PATH_ORIG": "/usr/mine"}), \
                mock.patch("subprocess.Popen", wraps=subprocess.Popen) as popen:
            self.make()
        self.assertEqual(popen.call_args.kwargs["env"]["LD_LIBRARY_PATH"], "/usr/mine")
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/tmp/decky"}), \
                mock.patch("subprocess.Popen", wraps=subprocess.Popen) as popen:
            self.make()
        self.assertNotIn("LD_LIBRARY_PATH", popen.call_args.kwargs["env"])

    def test_can_be_stopped(self):
        self.fake.clip()

        def stop():
            raise media.Stopped
        with self.assertRaises(media.Stopped):
            self.make(stop)
