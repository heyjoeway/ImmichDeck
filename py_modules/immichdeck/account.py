"""One Steam account's setup, history and import rules. Knows nothing about Decky or timing."""
import tempfile
import threading
import time
from pathlib import Path

from . import media, steam, store
from .immich import Immich, ImmichError, KeyProblem, Unreachable

NEW, FAILED, SKIPPED, IMPORTED, REMOVED, TRASHED = "new", "failed", "skipped", "imported", "removed", "trashed"
MODES = ("on", "off", "idle")  # idle: only when no game is running
INTERRUPTED = "The upload was interrupted."
SETTLE_SECONDS = 4  # how long an item has to stay the same before it counts as finished
RETRY_DELAYS = [60, 300, 1800, 7200, 43200]
DEFAULTS = {"server": None, "key": None, "user": None, "albums": [], "auto": "off", "ready": False}


class Account:
    """Blocking methods (scan, refresh, import_item) are for the worker, one at a time.

    Everything else is quick and can be called while one of those runs.
    """

    def __init__(self, steam_folder: Path, account_id: str, folder: Path, temp: Path, now=time.time):
        self.id = account_id
        self.steam_folder, self.temp, self.now = steam_folder, temp, now
        self.settings_file, self.history_file = folder / "settings.json", folder / "history.json"
        self.settings = {**DEFAULTS, **store.load(self.settings_file)}
        history = store.load(self.history_file)
        self.history: dict[str, dict] = history.get("items", {})  # items with no entry are new
        self.queue: list[str] = history.get("queue", [])  # chosen by hand
        self.lock = threading.RLock()
        self.items: dict[str, steam.Item] = {}
        self.unfinished: dict[str, tuple] = {}  # {key: (fingerprint, since)} for items Steam may still be writing
        self.found: dict[str, dict] = {}  # what the last refresh saw in Immich, by filename
        self.albums_missing: list[str] = []
        self.refreshed: float | None = None
        self.version: dict | None = None

    def save_settings(self, **changes):
        with self.lock:
            self.settings.update(changes)
            store.save(self.settings_file, self.settings)

    def save_history(self):
        with self.lock:
            store.save(self.history_file, {"items": self.history, "queue": self.queue})

    @property
    def signed_in(self) -> bool:
        return bool(self.settings["server"] and self.settings["key"])

    def client(self) -> Immich:
        return Immich(self.settings["server"], self.settings["key"])

    def status(self, key: str) -> str:
        return self.history.get(key, {}).get("status", NEW)

    # --- Setup

    def sign_in(self, server: str, key: str):
        """Checks a key and stores it."""
        client = Immich(server, key)
        client.check_key()
        user = client.user_id()
        with self.lock:
            changes = {"server": server, "key": key, "user": user}
            if user != self.settings["user"]:
                # What was imported into another library says nothing about this one.
                self.history = {k: r for k, r in self.history.items() if r["status"] == SKIPPED}
                self.queue, self.found = [], {}
                self.save_history()
                changes |= {"albums": [], "ready": False}
            self.refreshed = None
            self.save_settings(**changes)

    def sign_out(self):
        self.save_settings(key=None, ready=False)

    def finish_setup(self, keys: list[str]):
        """Imports these items, and marks the rest of what's there as skipped."""
        if self.refreshed is None:
            raise ImmichError("Still checking what's in Immich. Try again in a moment.")
        with self.lock:
            chosen = set(keys)
            for key in [*self.items, *self.unfinished]:
                if key not in chosen and self.status(key) in (NEW, FAILED):
                    self.history[key] = {"status": SKIPPED}
            self.enqueue(keys)  # this saves too
            self.save_settings(ready=True)

    # --- Reading Steam

    def scan(self) -> bool:
        """Looks for new items. Returns whether anything changed.

        An item counts once it's the same in two scans a few seconds apart, so nothing
        half-written is used.
        """
        time.tzset()  # notice if the device's time zone was changed
        library = steam.Library(self.steam_folder, self.id)
        ready, unfinished = {}, {}
        for item in library.screenshots() + library.clips():
            key = item.filename
            if key in self.items or (key in self.history and key not in self.unfinished):
                ready[key] = item
                continue
            try:
                fingerprint = item.fingerprint()
            except OSError:
                continue
            before, since = self.unfinished.get(key, (None, 0))
            if before != fingerprint:
                since = self.now()
            if before == fingerprint and self.now() - since >= SETTLE_SECONDS:
                ready[key] = item
            else:
                unfinished[key] = fingerprint, since
        with self.lock:
            added = ready.keys() - self.items.keys()
            changed = ready.keys() != self.items.keys() or unfinished.keys() != self.unfinished.keys()
            self.items, self.unfinished = ready, unfinished
            for key in added & self.found.keys():
                self.match(key, self.found[key])
            # Steam no longer has these.
            gone = [k for k in self.queue if k not in ready and k not in unfinished]
            if gone:
                self.queue = [k for k in self.queue if k not in gone]
                self.save_history()
        return changed

    # --- Comparing with Immich

    def match(self, key: str, asset: dict):
        """Records that Immich has an item."""
        record = self.history.get(key, {})
        if record.get("status") == IMPORTED and record.get("albums") and not asset["trashed"]:
            record["id"] = asset["id"]  # its album step has its own retries
            return
        # Albums are only still set if an import of ours was cut short.
        self.history[key] = {"status": TRASHED if asset["trashed"] else IMPORTED, "id": asset["id"],
                             "sha1": asset.get("sha1") or record.get("sha1"),
                             "albums": record.get("albums", []) if not asset["trashed"] else []}

    def refresh(self):
        """Updates every status from what's in Immich. Changes nothing unless every call works."""
        client, user = self.client(), self.settings["user"]
        client.check_key()
        version = client.call("GET", "/server/version")
        found = client.find("steam_", user)
        # Items that aren't under their usual name may have been renamed or matched by content.
        unseen = {k: r["sha1"] for k, r in self.history.items()
                  if k not in found and r.get("sha1") and r["status"] in (IMPORTED, TRASHED, REMOVED)}
        files = client.find_files(list(unseen.values()))
        albums = {a["id"] for a in client.albums(user)}

        with self.lock:
            if self.settings["user"] != user:
                return  # signed in as someone else meanwhile
            for key in self.items.keys() | self.unfinished.keys() | self.history.keys():
                record = self.history.get(key, {})
                if asset := found.get(key) or files.get(unseen.get(key)):
                    self.match(key, asset)
                elif record.get("status") in (IMPORTED, TRASHED):
                    self.history[key] = {**record, "status": REMOVED, "albums": []}
            self.albums_missing = [a["name"] for a in self.settings["albums"] if a["id"] not in albums]
            self.found, self.version, self.refreshed = found, version, self.now()
            self.save_history()

    # --- Choosing what to import

    def enqueue(self, keys) -> int:
        """Queues items chosen by hand, oldest first. Returns how many were added."""
        with self.lock:
            known = [k for k in keys if k in self.items or k in self.unfinished]
            known.sort(key=lambda k: self.items[k].taken.timestamp() if k in self.items else float("inf"))
            for key in known:
                self.history.get(key, {}).pop("retry_at", None)  # don't make someone wait for a retry
            added = [k for k in known if self.status(k) != TRASHED and k not in self.queue]
            self.queue += added
            self.save_history()
            return len(added)

    def import_new(self) -> int:
        return self.enqueue([k for k in self.items if self.status(k) in (NEW, FAILED)])

    def import_missing(self) -> int:
        return self.enqueue([k for k in self.items if self.status(k) in (NEW, FAILED, SKIPPED, REMOVED)])

    def next_item(self, game_running: bool) -> str | None:
        """Chosen items first, then unfinished album steps, then whatever auto-import wants."""
        with self.lock:
            if not self.settings["ready"]:
                return None
            due = [k for k in self.items if self.history.get(k, {}).get("retry_at", 0) <= self.now()]
            for key in self.queue:
                if key in due:
                    return key
            mode = self.settings["auto"]
            if mode == "idle" and game_running:
                return None
            for key in due:
                if self.status(key) == IMPORTED and self.history[key].get("albums"):
                    return key
            if mode != "off":
                wanted = [k for k in due if self.status(k) in (NEW, FAILED)]
                return min(wanted, key=lambda k: (self.status(k) == FAILED, self.items[k].taken.timestamp()), default=None)
            return None

    # --- Importing

    def record(self, key: str, **values):
        with self.lock:
            self.history[key] = values
            self.save_history()

    def fail(self, key: str, message: str, earlier: int, **values):
        """`earlier` is how many attempts failed before this one, which sets the wait for the next."""
        delay = RETRY_DELAYS[min(earlier, len(RETRY_DELAYS) - 1)]
        self.record(key, **{"status": FAILED, **values, "error": message,
                            "attempts": earlier + 1, "retry_at": self.now() + delay})

    def import_item(self, key: str, progress=lambda step, sent, total: None):
        """Imports one item and records the result. Needs a recent refresh.

        Raises Unreachable or KeyProblem, with the status unchanged, if the problem isn't the item.
        """
        with self.lock:
            item, client, user = self.items[key], self.client(), self.settings["user"]
            albums = [a["id"] for a in self.settings["albums"]]
        try:
            self.import_with(key, item, client, user, albums, progress)
        finally:
            with self.lock:
                if self.settings["user"] != user and self.history.pop(key, None):
                    self.save_history()  # someone else signed in meanwhile, and it isn't in their library

    def import_with(self, key, item, client, user, albums, progress):
        before = self.history.get(key)
        earlier = (before or {}).get("attempts", 0)
        if self.status(key) not in (IMPORTED, TRASHED):
            try:
                with tempfile.TemporaryDirectory(dir=self.temp) as folder:
                    self.send(key, item, client, albums, earlier, Path(folder), progress)
            except KeyProblem:
                with self.lock:
                    if before:
                        self.record(key, **before)
                    elif self.history.pop(key, None):
                        self.save_history()
                raise
            except (media.MediaError, ImmichError) as error:
                self.fail(key, str(error), earlier)
            except OSError as error:
                self.fail(key, f"Couldn't read or prepare the file: {error.strerror or error}", earlier)
            except (Unreachable, media.Stopped):
                raise
            except Exception as error:  # one odd item mustn't hold up the rest
                self.fail(key, f"Something unexpected went wrong: {error!r}", earlier)
        if self.status(key) == IMPORTED and self.history[key].get("albums"):
            progress("album", 0, 0)
            self.finish_albums(key, client, user)
        if self.history.get(key, {}).get("error") != INTERRUPTED:  # those are tried again by themselves
            self.dequeue(key)

    def dequeue(self, key: str):
        with self.lock:
            if key in self.queue:
                self.queue.remove(key)
                self.save_history()

    def send(self, key, item, client, albums, earlier, folder, progress):
        path = item.path
        if item.kind == "clip":
            progress("prepare", 0, 0)
            path = media.make_mp4(item, folder, lambda: progress("prepare", 0, 0))
        size, sha1 = path.stat().st_size, media.sha1(path)
        interrupted = self.history.get(key, {}).get("albums", [])

        if asset := client.find_files([sha1]).get(sha1):
            # Already there: either a match, whose albums are left alone, or an upload of ours
            # that finished although its answer never arrived.
            self.record(key, status=TRASHED if asset["trashed"] else IMPORTED, id=asset["id"], sha1=sha1,
                        albums=[] if asset["trashed"] else interrupted)
            return
        # Recorded first, so an interruption at any point leaves a failed item that remembers its albums.
        self.fail(key, INTERRUPTED, earlier, sha1=sha1, albums=albums)
        try:
            result = client.upload(path, item.filename, item.taken.isoformat(timespec="seconds"),
                                   media.sidecar(item), sha1, lambda sent: progress("upload", sent, size))
        except Unreachable:
            return
        self.record(key, status=IMPORTED, id=result["id"], sha1=sha1,
                    albums=albums if result["status"] == "created" else [])

    def finish_albums(self, key, client, user):
        """Adds an imported item to its albums. If that fails, only this step is tried again."""
        record = {k: v for k, v in self.history[key].items() if k in ("status", "id", "sha1", "albums")}
        try:
            existing = {a["id"] for a in client.albums(user)}
            if albums := [a for a in record["albums"] if a in existing]:
                client.add_to_albums(record["id"], albums)
        except (KeyProblem, Unreachable):
            raise
        except ImmichError as error:
            self.fail(key, str(error), self.history[key].get("attempts", 0), **record)
            return
        with self.lock:
            missing = [a["name"] for a in self.settings["albums"] if a["id"] in record["albums"] and a["id"] not in existing]
            self.albums_missing = list(dict.fromkeys(self.albums_missing + missing))
        self.record(key, status=IMPORTED, id=record["id"], sha1=record["sha1"], albums=[])

    # --- For the interface

    def list_items(self) -> list[dict]:
        with self.lock:
            return [{"key": key, "kind": item.kind, "game": item.game, "taken": item.taken.isoformat(),
                     "status": self.status(key), "queued": key in self.queue, "warning": item.warning,
                     "error": self.history.get(key, {}).get("error", "")}
                    for key, item in sorted(self.items.items(), key=lambda i: i[1].taken, reverse=True)]

    def counts(self) -> dict[str, int]:
        with self.lock:
            statuses = [self.status(k) for k in self.items]
            return {s: statuses.count(s) for s in (NEW, FAILED, SKIPPED, IMPORTED, REMOVED, TRASHED)}
