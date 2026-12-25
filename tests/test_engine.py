"""Runs the whole backend against sample Steam folders and the stand-in server."""
import asyncio
import json
import logging
import stat
import shutil
import tempfile
import unittest
import unittest.mock
from base64 import b64decode, b64encode
from pathlib import Path

from immichdeck.account import FAILED, IMPORTED, NEW, REMOVED, SKIPPED, TRASHED
from immichdeck.engine import Engine
from immichdeck.immich import PERMISSIONS, ImmichError

from .fake_immich import FakeImmich
from .fake_steam import ACCOUNT, OTHER, OTHER_STEAM_ID, STEAM_ID, FakeSteam

UPLOAD, ALBUMS, SEARCH = ("POST", "/assets"), ("PUT", "/albums/assets"), ("POST", "/search/metadata")


class EngineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.immich = FakeImmich()
        self.addCleanup(self.immich.close)
        self.steam = FakeSteam(self.home)
        self.time = 1_800_000_000.0
        self.events = []
        self.log = logging.getLogger("test")
        self.log.disabled = True
        self.start()

    def start(self):
        """Starts the plugin, or restarts it."""
        async def notify(event, value):
            json.dumps(value)
            self.events.append((event, value))
        self.engine = Engine(self.home, self.home / "data", self.home / "temp", "deck", notify, self.log, lambda: self.time)

    async def restart(self):
        self.start()
        await self.engine.set_steam(STEAM_ID, False)
        await self.settle()

    async def settle(self):
        """Lets the worker run until there's nothing left to do."""
        for _ in range(3):
            while await self.engine.step():
                pass
            self.time += 5

    async def wait(self, seconds):
        self.time += seconds
        await self.settle()

    async def set_up(self, auto="off", albums=(), import_existing=False, steam_id=STEAM_ID, user="user-1"):
        await self.engine.set_steam(steam_id, False)
        await self.engine.use_key(self.immich.base, self.immich.key(user))
        await self.settle()
        await self.engine.set_albums(list(albums))
        await self.engine.set_auto(auto)
        await self.engine.finish_setup(list(self.statuses()) if import_existing else [])
        await self.settle()

    def statuses(self) -> dict:
        return {i["key"]: i["status"] for i in self.engine.active().list_items()}

    def item(self, key) -> dict:
        return next(i for i in self.engine.active().list_items() if i["key"] == key)

    def notices(self) -> list:
        return [value["kind"] for event, value in self.events if event == "notice"]

    async def do(self, action):
        """`action` is "new", "missing" or a list of items chosen by hand."""
        def choose(account):
            if action == "new":
                return account.import_new()
            return account.import_missing() if action == "missing" else account.enqueue(action)
        await self.engine.start_import(choose)
        await self.settle()

    # --- Setup

    async def test_nothing_happens_before_setup(self):
        self.steam.screenshot()
        await self.settle()
        self.assertEqual(self.engine.state(), {"account": None})
        await self.engine.set_steam(STEAM_ID, False)
        await self.settle()
        self.assertEqual((self.immich.calls, self.engine.state()["signedIn"]), ([], False))

    async def test_wizard(self):
        shot, there = self.steam.screenshot(), self.steam.screenshot("20260101000000_1.jpg")
        self.immich.add(there)
        album = self.immich.album("Games")
        await self.engine.set_steam(STEAM_ID, False)
        server = await self.engine.check_server(self.immich.address)
        self.assertEqual(server, {"server": self.immich.base, "version": "3.4.3", "tested": True,
                                  "encrypted": False, "passwordLogin": True, "permissions": PERMISSIONS})
        await self.engine.sign_in(server["server"], "me@example.com", "secret password")
        await self.settle()
        self.assertEqual([a["name"] for a in await self.engine.get_albums()], ["Games"])
        await self.engine.set_albums([album])
        await self.engine.set_auto("on")
        await self.settle()
        state = self.engine.state()
        self.assertEqual((state["counts"][NEW], state["counts"][IMPORTED], state["ready"]), (1, 1, False))
        self.assertEqual(self.immich.uploads(), 0)  # nothing before the last step is answered
        await self.engine.finish_setup([shot])
        await self.settle()
        self.assertEqual(self.statuses(), {shot: IMPORTED, there: IMPORTED})
        self.assertEqual(self.immich.album_list[album["id"]]["assets"], [self.immich.named(shot)["id"]])
        self.assertEqual([k["name"] for k in self.immich.keys.values()], ["ImmichDeck deck"])

    async def test_wizard_can_tell_when_the_first_scan_has_settled(self):
        self.steam.screenshot()
        await self.engine.set_steam(STEAM_ID, False)
        await self.engine.use_key(self.immich.base, self.immich.key())
        await self.engine.step()
        self.assertEqual((self.engine.state()["settling"], self.engine.state()["counts"][NEW]), (1, 0))
        self.time += 5
        events = len(self.events)
        await self.engine.step()
        self.assertEqual((self.engine.state()["settling"], self.engine.state()["counts"][NEW]), (0, 1))
        self.assertGreater(len(self.events), events)  # the interface hears about it

    async def test_finishing_setup_imports_only_what_was_picked(self):
        picked, other = self.steam.screenshot(), self.steam.screenshot("20260101000000_1.jpg")
        trashed = self.steam.screenshot("20260102000000_1.jpg")
        self.immich.add(trashed, trashed=True)
        await self.engine.set_steam(STEAM_ID, False)
        await self.engine.use_key(self.immich.base, self.immich.key())
        await self.settle()
        await self.engine.set_auto("on")
        await self.engine.finish_setup([picked, trashed, "gone.jpg"])
        await self.settle()
        self.assertEqual(self.statuses(), {picked: IMPORTED, other: SKIPPED, trashed: TRASHED})
        self.assertEqual((self.immich.uploads(), self.engine.state()["queued"]), (1, 0))

    async def test_declining_existing_items_skips_them(self):
        old = self.steam.screenshot()
        await self.set_up("on")
        self.assertEqual((self.statuses(), self.immich.uploads()), ({old: SKIPPED}, 0))
        new = self.steam.screenshot("20261121000000_1.jpg")
        await self.settle()
        self.assertEqual(self.statuses(), {old: SKIPPED, new: IMPORTED})

    async def test_neither_the_password_nor_the_key_leaks(self):
        self.steam.screenshot()
        await self.engine.set_steam(STEAM_ID, False)
        await self.engine.sign_in(self.immich.base, "me@example.com", "secret password")
        await self.settle()
        [key] = self.immich.keys
        shown = json.dumps([self.events, self.engine.state(), self.engine.active().list_items()])
        self.assertNotIn(key, shown)
        files = [p for p in (self.home / "data").rglob("*") if p.is_file()]
        self.assertEqual({p.name for p in files if key in p.read_text()}, {"settings.json"})
        self.assertFalse([p for p in files if "secret password" in p.read_text() or "me@example.com" in p.read_text()])
        self.assertEqual({stat.S_IMODE(p.stat().st_mode) for p in files}, {0o600})

    async def test_signing_out_forgets_the_key(self):
        await self.set_up("on")
        await self.engine.sign_out()
        self.steam.screenshot()
        calls = len(self.immich.calls)
        await self.settle()
        self.assertEqual(len(self.immich.calls), calls)
        self.assertNotIn(next(iter(self.immich.keys)), "".join(
            p.read_text() for p in (self.home / "data").rglob("*") if p.is_file()))

    async def test_signing_in_as_someone_else_starts_afresh(self):
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        await self.engine.use_key(self.immich.base, self.immich.key("user-2"))
        await self.settle()
        self.assertEqual((self.statuses(), self.engine.state()["ready"]), ({shot: NEW}, False))

    async def test_signing_in_as_someone_else_during_an_import(self):
        shot = self.steam.screenshot()
        await self.set_up()
        loop, other = asyncio.get_running_loop(), self.immich.key("user-2")
        self.immich.on_upload = lambda: asyncio.run_coroutine_threadsafe(
            self.engine.use_key(self.immich.base, other), loop).result()
        await self.do([shot])
        self.assertEqual(self.immich.named(shot)["owner"], "user-1")
        self.assertEqual(self.statuses(), {shot: NEW})

    async def test_bad_pasted_key(self):
        await self.engine.set_steam(STEAM_ID, False)
        for key in ("", "two\nlines", "wrong"):
            with self.subTest(key), self.assertRaises(ImmichError):
                await self.engine.use_key(self.immich.base, key)
        self.assertFalse(self.engine.state()["signedIn"])

    # --- Statuses and import rules

    async def test_import_rules_table(self):
        """The table under "Statuses and import rules" in the design."""
        table = {NEW: (True, True, True), FAILED: (True, True, True), SKIPPED: (False, False, True),
                 IMPORTED: (False, False, False), REMOVED: (False, False, True), TRASHED: (False, False, False)}
        by_hand = {NEW, FAILED, SKIPPED, REMOVED}  # imported ones are already there
        shot = self.steam.screenshot()
        await self.set_up()
        account = self.engine.active()
        for status, (auto, new, missing) in table.items():
            for action, expected in (("auto", auto), ("new", new), ("missing", missing), ([shot], status in by_hand)):
                with self.subTest(status=status, action=action):
                    self.immich.assets.clear()
                    account.history = {} if status == NEW else {shot: {"status": status, "sha1": "0" * 40}}
                    if status in (IMPORTED, TRASHED):
                        self.immich.add(shot, trashed=status == TRASHED)
                    self.engine.refresh_wanted = True
                    uploads = self.immich.uploads()
                    await self.settle()
                    self.assertEqual(self.statuses()[shot], status)
                    if action == "auto":
                        await self.engine.set_auto("on")
                        await self.settle()
                        await self.engine.set_auto("off")
                    else:
                        await self.do(action)
                    self.assertEqual(self.immich.uploads() - uploads, int(expected))
                    self.assertEqual(self.statuses()[shot], IMPORTED if expected else status)

    async def test_second_run_and_reinstall_upload_nothing(self):
        self.steam.screenshot()
        self.steam.screenshot("20261121000000_1.jpg")
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.immich.uploads(), 2)
        await self.restart()
        shutil.rmtree(self.home / "data")
        self.start()
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.immich.uploads(), 2)
        self.assertEqual(set(self.statuses().values()), {IMPORTED})

    async def test_removed_trashed_and_restored(self):
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        asset = self.immich.named(shot)["id"]
        for change, expected in ((lambda: self.immich.assets[asset].update(trashed=True), TRASHED),
                                 (lambda: self.immich.assets[asset].update(trashed=False), IMPORTED),
                                 (lambda: self.immich.assets.pop(asset), REMOVED)):
            change()
            await self.engine.refresh()
            await self.settle()
            self.assertEqual(self.statuses(), {shot: expected})
        self.assertEqual(self.immich.uploads(), 1)

    async def test_renamed_in_immich_still_counts_as_imported(self):
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        self.immich.assets[self.immich.named(shot)["id"]]["filename"] = "renamed.jpg"
        await self.engine.refresh()
        await self.settle()
        self.assertEqual(self.statuses(), {shot: IMPORTED})

    async def test_matches_keep_their_albums(self):
        named, copy = self.steam.screenshot(), self.steam.screenshot("20260101000000_1.jpg", content="same picture")
        self.immich.add(named)
        self.immich.add("added by hand.jpg", b"same picture")
        album = self.immich.album("Games")
        await self.set_up("on", [album], import_existing=True)
        self.assertEqual(self.statuses(), {named: IMPORTED, copy: IMPORTED})
        self.assertEqual((self.immich.uploads(), self.immich.album_list[album["id"]]["assets"]), (0, []))

    async def test_partners_items_dont_count(self):
        shot = self.steam.screenshot()
        self.immich.add(shot, owner="user-2")
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.immich.uploads(), 1)

    async def test_exact_copy_in_the_trash_is_not_uploaded(self):
        shot = self.steam.screenshot(content="same picture")
        self.immich.add("other name.jpg", b"same picture", trashed=True)
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.engine.active().enqueue([shot]), 0)
        self.assertEqual((self.statuses(), self.immich.uploads()), ({shot: TRASHED}, 0))

    async def test_turning_auto_import_on_catches_up(self):
        await self.set_up("off")
        shot = self.steam.screenshot()
        await self.settle()
        self.assertEqual(self.statuses(), {shot: NEW})
        await self.engine.set_auto("on")
        await self.settle()
        self.assertEqual(self.statuses(), {shot: IMPORTED})

    async def test_only_when_no_game_is_running(self):
        await self.set_up("idle")
        await self.engine.set_steam(STEAM_ID, True)
        first, second = self.steam.screenshot(), self.steam.screenshot("20261121000000_1.jpg")
        await self.settle()
        self.assertEqual(self.immich.uploads(), 0)
        await self.do([second])  # by hand runs anyway
        self.assertEqual(self.statuses(), {first: NEW, second: IMPORTED})
        await self.engine.set_steam(STEAM_ID, False)
        await self.settle()
        self.assertEqual(self.statuses(), {first: IMPORTED, second: IMPORTED})

    async def test_game_starting_lets_the_current_item_finish(self):
        await self.set_up("idle")
        self.immich.on_upload = lambda: setattr(self.engine, "game_running", True)
        for n in range(3):
            self.steam.screenshot(f"2026112100000{n}_1.jpg")
        await self.settle()
        self.assertEqual(sorted(self.statuses().values()), [IMPORTED, NEW, NEW])

    async def test_imports_oldest_first(self):
        for n in (2, 0, 1):
            self.steam.screenshot(f"2026112100000{n}_1.jpg", created=1795000000 + n)
        await self.set_up("on", import_existing=True)
        self.assertEqual([a["filename"][-9:] for a in self.immich.assets.values()],
                         ["000_1.jpg", "001_1.jpg", "002_1.jpg"])

    async def test_items_still_being_written_wait(self):
        await self.set_up("on")
        shot = self.steam.screenshot(content="half")
        await self.engine.step()
        self.steam.screenshot(content="half and more")
        self.time += 5
        await self.engine.step()
        await self.engine.step()  # straight away, as during a busy queue
        self.assertEqual(self.statuses(), {})
        await self.wait(5)
        self.assertEqual(self.immich.named(shot)["content"], b"half and more")

    # --- When something goes wrong

    async def test_server_unreachable(self):
        shot = self.steam.screenshot()
        await self.set_up("on")
        await self.do("missing")
        new = self.steam.screenshot("20261121000000_1.jpg")
        self.immich.fail = {call: 502 for call in [("GET", "/api-keys/me"), UPLOAD, SEARCH, ("POST", "/assets/bulk-upload-check")]}
        for _ in range(20):
            await self.wait(300)
        self.assertEqual(self.statuses(), {shot: IMPORTED, new: NEW})
        self.assertEqual(self.notices(), ["offline"])
        self.assertEqual(self.engine.state()["problem"]["kind"], "offline")
        self.immich.fail = {}
        await self.wait(600)
        self.assertEqual((self.statuses()[new], self.engine.state()["problem"]), (IMPORTED, None))

    async def test_failed_check_never_marks_items_removed(self):
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        self.immich.assets.clear()
        for error in (500, 502, 401):
            self.immich.fail = {("GET", "/albums"): error}  # the last call of a refresh
            await self.engine.refresh()
            await self.settle()
            self.assertEqual(self.statuses(), {shot: IMPORTED})

    async def test_key_rejected_or_missing_a_permission(self):
        for change, text in ((lambda keys: keys.clear(), "rejected"),
                             (lambda keys: [k["permissions"].remove("asset.upload") for k in keys.values()], "asset.upload")):
            with self.subTest(text):
                self.events.clear()
                shutil.rmtree(self.home / "data", ignore_errors=True)
                self.start()
                await self.set_up("on")
                shot = self.steam.screenshot(f"20261121000000_{len(text)}.jpg")
                change(self.immich.keys)
                self.engine.refresh_wanted = True
                await self.settle()
                await self.wait(3600)
                self.assertEqual((self.statuses()[shot], self.notices()), (NEW, ["key"]))
                self.assertIn(text, self.engine.state()["problem"]["message"])
                await self.engine.use_key(self.immich.base, self.immich.key())
                await self.settle()
                self.assertEqual((self.statuses()[shot], self.engine.state()["problem"]), (IMPORTED, None))

    async def test_key_problem_during_an_upload_changes_no_status(self):
        await self.set_up("on")
        shot = self.steam.screenshot()
        self.immich.fail = {UPLOAD: 403}
        await self.settle()
        await self.wait(3600)
        self.assertEqual((self.statuses(), self.notices()), ({shot: NEW}, ["key"]))

    async def test_upload_interrupted(self):
        """The file arrives but the answer doesn't, so the album step is still owed."""
        album = self.immich.album("Games")
        await self.set_up("off", [album])
        shot = self.steam.screenshot()
        await self.settle()
        self.immich.drop = {UPLOAD}
        await self.do([shot])
        self.assertEqual(self.statuses(), {shot: FAILED})
        self.immich.drop = set()
        await self.wait(600)
        self.assertEqual(self.statuses(), {shot: IMPORTED})
        self.assertEqual(self.immich.album_list[album["id"]]["assets"], [self.immich.named(shot)["id"]])
        self.assertEqual(self.immich.uploads(), 1)

    async def test_power_loss_during_an_upload(self):
        shot = self.steam.screenshot()
        await self.set_up()
        saved = []
        self.immich.on_upload = lambda: saved.append((self.home / f"data/{ACCOUNT}/history.json").read_text())
        await self.do([shot])
        self.immich.assets.clear()
        (self.home / f"data/{ACCOUNT}/history.json").write_text(saved[0])  # as it was mid-upload
        await self.restart()
        await self.wait(60)
        self.assertEqual((self.statuses(), self.immich.uploads()), ({shot: IMPORTED}, 2))

    async def test_failed_items_are_retried_with_increasing_delays(self):
        await self.set_up("on")
        bad, good = self.steam.screenshot(), self.steam.screenshot("20261121000000_1.jpg")
        self.immich.fail = {UPLOAD: 500}
        attempts = []
        before = self.immich.uploads()
        for _ in range(950):
            await self.engine.step()
            if self.immich.uploads() > before:
                before = self.immich.uploads()
                attempts.append(self.time)
            self.time += 60
        gaps = [b - a for a, b in zip(attempts, attempts[1:]) if b - a > 90]
        self.assertEqual(gaps, sorted(gaps))
        self.assertEqual(len(gaps), 4)
        for gap, delay in zip(gaps, [300, 1800, 7200, 43200]):
            self.assertAlmostEqual(gap, delay, delta=120)
        self.assertIn("Failed on purpose", self.item(bad)["error"])
        self.immich.fail = {}
        await self.do("new")  # by hand doesn't wait for the next retry
        self.assertEqual(self.statuses(), {bad: IMPORTED, good: IMPORTED})

    async def test_only_the_album_step_is_retried(self):
        album = self.immich.album("Games")
        await self.set_up("on", [album])
        self.immich.fail = {ALBUMS: 500}
        shot = self.steam.screenshot()
        await self.settle()
        self.assertEqual(self.statuses(), {shot: IMPORTED})
        self.assertIn("Failed on purpose", self.item(shot)["error"])
        await self.restart()
        self.immich.fail = {}
        await self.wait(60)
        self.assertEqual(self.immich.album_list[album["id"]]["assets"], [self.immich.named(shot)["id"]])
        self.assertEqual((self.immich.uploads(), self.item(shot)["error"]), (1, ""))

    async def test_a_chosen_album_was_deleted(self):
        gone, kept = self.immich.album("Gone"), self.immich.album("Kept")
        await self.set_up("on", [gone, kept])
        del self.immich.album_list[gone["id"]]
        shot = self.steam.screenshot()
        await self.settle()
        self.assertEqual(self.immich.album_list[kept["id"]]["assets"], [self.immich.named(shot)["id"]])
        [warning] = self.engine.state()["warnings"]
        self.assertIn("Gone", warning)

    async def test_changing_albums_affects_later_imports_only(self):
        first, second = self.immich.album("First"), self.immich.album("Second")
        a = self.steam.screenshot()
        await self.set_up("on", [first], import_existing=True)
        await self.engine.set_albums([second])
        b = self.steam.screenshot("20261121000000_1.jpg")
        await self.settle()
        self.assertEqual(self.immich.album_list[first["id"]]["assets"], [self.immich.named(a)["id"]])
        self.assertEqual(self.immich.album_list[second["id"]]["assets"], [self.immich.named(b)["id"]])

    async def test_untested_version_warns_but_works(self):
        self.immich.version["major"] = 4
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.statuses(), {shot: IMPORTED})
        self.assertIn("only tested with Immich 3", self.engine.state()["warnings"][0])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg isn't installed")
    async def test_clips(self):
        good, bad = self.steam.clip(), self.steam.clip("20261120_040000")
        next(self.steam.user.rglob("clip_570_20261120_040000/**/chunk-stream0-00002.m4s")).unlink()
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.statuses(), {good: IMPORTED, bad: FAILED, shot: IMPORTED})
        self.assertIn("damaged", self.item(bad)["error"])
        self.assertEqual(self.immich.named(good)["content"][4:8], b"ftyp")
        self.assertEqual(self.immich.uploads(), 2)
        self.assertEqual(list((self.home / "temp").iterdir()), [])

    async def test_clips_fail_and_screenshots_work_without_ffmpeg(self):
        for part in ("session.mpd", "init-stream0.m4s"):
            self.steam.write(f"gamerecordings/clips/clip_570_20261120_033846/video/a/{part}", "x")
        shot, clip = self.steam.screenshot(), "steam_570_20261120_033846.mp4"
        with unittest.mock.patch("shutil.which", return_value=None):
            await self.set_up("on", import_existing=True)
        self.assertEqual(self.statuses(), {shot: IMPORTED, clip: FAILED})
        self.assertIn("ffmpeg isn't installed", self.item(clip)["error"])

    async def test_state_names_the_account_and_the_last_result(self):
        self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        state = self.engine.state()
        self.assertEqual(state["name"], "Player One")
        self.assertEqual(state["last"], {"game": "Dota 2", "kind": "screenshot", "status": IMPORTED, "error": ""})
        await self.engine.set_steam(OTHER_STEAM_ID, False)
        self.assertEqual((self.engine.state()["name"], self.engine.state()["last"]), ("Player Two", None))

    async def test_thumbnails(self):
        shot = self.steam.screenshot()
        await self.set_up()
        self.assertEqual(await self.engine.thumbnail(shot), "data:image/jpeg;base64," + b64encode(b"small").decode())
        self.assertEqual(await self.engine.thumbnail("../../settings.json"), "")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg isn't installed")
    async def test_clip_thumbnails(self):
        made, damaged = self.steam.clip(), self.steam.clip("20261120_040000")
        next(self.steam.user.rglob("clip_570_20261120_040000/**/init-stream0.m4s")).write_bytes(b"x")
        self.steam.write(f"{self.steam.user}/gamerecordings/clips/clip_570_20261120_033846/thumbnail.jpg", "Steam's own")
        await self.set_up()
        self.assertEqual(await self.engine.thumbnail(made), "data:image/jpeg;base64," + b64encode(b"Steam's own").decode())
        next(self.steam.user.rglob("thumbnail.jpg")).unlink()
        self.assertTrue(b64decode((await self.engine.thumbnail(made)).split(",")[1]).startswith(b"\xff\xd8"))
        self.assertEqual(await self.engine.thumbnail(damaged), "")

    async def test_steams_files_never_change(self):
        self.steam.screenshot()
        if shutil.which("ffmpeg"):
            self.steam.clip()
        before = self.steam.snapshot()
        await self.set_up("on", import_existing=True)
        self.assertEqual(self.steam.snapshot(), before)

    async def test_damaged_history_file(self):
        shot = self.steam.screenshot()
        await self.set_up("on", import_existing=True)
        (self.home / f"data/{ACCOUNT}/history.json").write_text("{")
        await self.restart()
        self.assertEqual((self.statuses(), self.immich.uploads()), ({shot: IMPORTED}, 1))
        self.assertTrue((self.home / f"data/{ACCOUNT}/history.damaged").exists())

    # --- Steam accounts

    async def test_each_account_has_its_own_setup_and_media(self):
        other_steam = FakeSteam(self.home, OTHER)
        mine, theirs = self.steam.screenshot(), other_steam.screenshot("20260101000000_1.jpg")
        await self.set_up("on", import_existing=True)
        self.assertEqual(list(self.statuses()), [mine])
        await self.engine.set_steam(OTHER_STEAM_ID, False)
        await self.settle()
        self.assertEqual((self.engine.state()["signedIn"], self.immich.uploads()), (False, 1))
        await self.set_up("off", steam_id=OTHER_STEAM_ID, user="user-2")
        self.assertEqual(self.statuses(), {theirs: SKIPPED})
        self.steam.screenshot("20261121000000_1.jpg")
        await self.wait(3600)
        self.assertEqual(self.immich.uploads(), 1)  # the first account isn't signed in, so it waits
        await self.engine.set_steam(STEAM_ID, False)
        await self.settle()
        self.assertEqual((self.engine.state()["auto"], self.immich.uploads()), ("on", 2))

    async def test_switching_during_a_check(self):
        FakeSteam(self.home, OTHER)
        await self.set_up("off")
        shot = self.steam.screenshot()
        await self.settle()
        account = self.engine.active()
        refresh, loop = account.refresh, asyncio.get_running_loop()

        def switch():
            refresh()
            asyncio.run_coroutine_threadsafe(self.engine.set_steam(OTHER_STEAM_ID, False), loop).result()
        account.refresh = switch
        await self.engine.set_auto("on")
        await self.wait(3600)
        self.assertEqual((account.status(shot), self.immich.uploads()), (NEW, 0))

    async def test_switching_during_an_import(self):
        FakeSteam(self.home, OTHER)
        keys = [self.steam.screenshot(f"2026112100000{n}_1.jpg") for n in range(3)]
        await self.set_up()
        loop = asyncio.get_running_loop()
        self.immich.on_upload = lambda: asyncio.run_coroutine_threadsafe(
            self.engine.set_steam(OTHER_STEAM_ID, False), loop).result()
        await self.do(keys)
        self.assertEqual(self.immich.uploads(), 1)
        shown = [v["activity"] for e, v in self.events if e == "state" and v["account"] == OTHER]
        self.assertEqual(set(shown), {None})  # one account's import isn't shown to another
        self.immich.on_upload = lambda: None
        await self.restart()
        self.assertEqual(set(self.statuses().values()), {IMPORTED})

    # --- The worker itself

    async def test_worker_runs_and_stops(self):
        await self.set_up("on")
        worker = asyncio.create_task(self.engine.run())
        shot = self.steam.screenshot()
        for _ in range(200):
            self.time += 5
            self.engine.wake.set()
            await asyncio.sleep(0.01)
            if self.statuses().get(shot) == IMPORTED:
                break
        self.engine.stop()
        await asyncio.wait_for(worker, 2)
        self.assertEqual(self.statuses(), {shot: IMPORTED})
        steps = [v["activity"]["step"] for e, v in self.events if e == "state" and v.get("activity")]
        self.assertIn("upload", steps)

    async def test_worker_survives_surprises(self):
        await self.set_up("on")
        self.engine.active().scan = lambda: 1 / 0
        worker = asyncio.create_task(self.engine.run())
        await asyncio.sleep(0.1)
        self.assertEqual(self.engine.state()["problem"], {"kind": "other", "message": "Something unexpected went wrong."})
        self.assertFalse(worker.done())
        self.engine.stop()
        await asyncio.wait_for(worker, 2)
