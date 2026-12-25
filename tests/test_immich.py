import hashlib
import tempfile
import unittest
from pathlib import Path

from immichdeck.immich import PERMISSIONS, Immich, ImmichError, KeyProblem, Unreachable

from .fake_immich import FakeImmich


class ImmichTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeImmich()
        self.addCleanup(self.fake.close)
        self.client = Immich(self.fake.base, self.fake.key())

    def test_address_forms(self):
        host = self.fake.address.removeprefix("http://")
        for address in (self.fake.address, self.fake.address + "/", f" {self.fake.address}/api ", host):
            client, version = Immich.connect(address)
            self.assertEqual((client.base, version["major"]), (self.fake.base, 3))

    def test_bad_addresses(self):
        for address in ("", "http://", "photos example com", "ftp://127.0.0.1", "http://127.0.0.1:1"):
            with self.subTest(address), self.assertRaises((ImmichError, Unreachable)):
                Immich.connect(address)

    def test_signing_in_leaves_only_a_limited_key(self):
        key = Immich(self.fake.base).create_key("me@example.com", "secret password", "ImmichDeck deck")
        self.assertEqual(self.fake.keys[key], {"name": "ImmichDeck deck", "permissions": PERMISSIONS, "user": "user-1"})
        self.assertEqual(self.fake.sessions, {})
        Immich(self.fake.base, key).check_key()

    def test_wrong_password(self):
        with self.assertRaisesRegex(ImmichError, "didn't accept") as caught:
            Immich(self.fake.base).create_key("me@example.com", "wrong", "x")
        self.assertNotIsInstance(caught.exception, KeyProblem)

    def test_password_is_not_sent_if_password_sign_in_is_off(self):
        self.fake.password_login = False
        with self.assertRaisesRegex(ImmichError, "Paste an API key"):
            Immich(self.fake.base).create_key("me@example.com", "secret password", "x")
        self.assertNotIn(("POST", "/auth/login"), self.fake.calls)

    def test_key_checks(self):
        with self.assertRaisesRegex(KeyProblem, "rejected"):
            Immich(self.fake.base, "wrong").check_key()
        with self.assertRaisesRegex(KeyProblem, "missing permissions: user.read"):
            Immich(self.fake.base, self.fake.key(permissions=PERMISSIONS[:-1])).check_key()
        Immich(self.fake.base, self.fake.key(permissions=["all"])).check_key()

    def test_find_skips_partners_and_similar_names(self):
        mine = self.fake.add("steam_570_a.jpg")
        self.fake.add("steam_570_b.jpg", owner="user-2")
        self.fake.add("my steam_570_c.jpg")
        self.assertEqual({k: v["id"] for k, v in self.client.find("steam_", "user-1").items()}, {"steam_570_a.jpg": mine})

    def test_find_reads_every_page(self):
        self.fake.page_size = 2
        for n in range(5):
            self.fake.add(f"steam_{n}.jpg")
        self.assertEqual(len(self.client.find("steam_", "user-1")), 5)

    def test_find_prefers_the_copy_outside_the_trash(self):
        for order in ((True, False), (False, True)):
            self.fake.assets.clear()
            for n, trashed in enumerate(order):
                self.fake.add("steam_1.jpg", b"%d" % n, trashed=trashed)
            self.assertFalse(self.client.find("steam_", "user-1")["steam_1.jpg"]["trashed"])

    def test_upload_sends_the_file_unchanged(self):
        content = bytes(range(256)) * 9000
        with tempfile.NamedTemporaryFile() as file:
            Path(file.name).write_bytes(content)
            sha1, seen = hashlib.sha1(content).hexdigest(), []
            arguments = Path(file.name), "steam_1.jpg", "2026-11-19T21:28:26-06:00", "<xmp/>", sha1, seen.append
            self.assertEqual(self.client.upload(*arguments)["status"], "created")
            self.assertEqual(self.client.upload(*arguments)["status"], "duplicate")
        self.assertEqual(self.fake.named("steam_1.jpg")["content"], content)
        self.assertEqual((seen[0], max(seen)), (0, len(content)))

    def test_albums_leaves_out_view_only_ones(self):
        self.fake.album("Mine")
        self.fake.album("Shared with me", role="editor")
        self.fake.album("Look only", role="viewer")
        self.assertEqual([a["name"] for a in self.client.albums("user-1")], ["Mine", "Shared with me"])

    def test_gateway_errors_count_as_unreachable(self):
        self.fake.fail[("GET", "/albums")] = 502
        with self.assertRaises(Unreachable):
            self.client.albums("user-1")
        self.fake.fail[("GET", "/albums")] = 500
        with self.assertRaises(ImmichError):
            self.client.albums("user-1")
