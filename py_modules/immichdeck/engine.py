"""The worker that scans, refreshes and imports, one thing at a time, for the active account."""
import asyncio
import base64
import re
import shutil
import threading
import time
from pathlib import Path

from . import media, steam
from .account import MODES, Account
from .immich import PERMISSIONS, TESTED_MAJOR, Immich, ImmichError, KeyProblem, Unreachable
from .media import Stopped

SCAN_SECONDS = 5
REFRESH_SECONDS = 15 * 60
FRESH_SECONDS = 5 * 60  # how recent a refresh has to be before importing
OFFLINE_DELAYS = [30, 60, 120, 300, 600]


class Engine:
    def __init__(self, home: Path, data: Path, temp: Path, device: str, notify, log, now=time.time):
        """`notify` is an async function that takes an event name and a value."""
        self.home, self.data, self.temp, self.device = home, data, temp, device
        self.notify, self.log, self.now = notify, log, now
        self.accounts: dict[str, Account] = {}
        self.current: Account | None = None
        self.game_running = True  # until the interface says otherwise
        self.activity: dict | None = None
        self.last: dict[str, dict] = {}  # {account ID: how the last import went}
        self.names: dict[str, str] = {}  # {account ID: the name that Steam shows}
        self.thumbnails = asyncio.Semaphore(3)
        self.problems: dict[str, dict] = {}  # {account ID: {kind, message, tries, retry_at, notified}}
        self.refresh_wanted = False
        self.wake, self.stopping = asyncio.Event(), threading.Event()
        # Left behind if the device lost power while a clip was being prepared.
        shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)

    # --- The worker

    async def run(self):
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                busy = await self.step()
            except Stopped:
                return
            except Exception as error:
                self.log.exception("The worker hit an unexpected problem")
                if self.current:
                    await self.hold(self.current, error)
                busy = False
            if not busy:
                try:
                    await asyncio.wait_for(self.wake.wait(), SCAN_SECONDS)
                except TimeoutError:
                    pass

    def stop(self):
        self.stopping.set()
        self.wake.set()

    async def step(self) -> bool:
        """Does the next thing there is to do. Returns whether to go straight on."""
        account = self.current
        if not account or not account.signed_in:
            return False
        if await asyncio.to_thread(account.scan):
            await self.changed()
        if self.waiting(account):
            return False
        try:
            due = REFRESH_SECONDS if account.next_item(self.game_running) is None else FRESH_SECONDS
            if self.refresh_wanted or account.refreshed is None or self.now() - account.refreshed >= due:
                self.refresh_wanted = False
                await asyncio.to_thread(account.refresh)
                await self.changed()
            if account is not self.current or not account.signed_in:
                return True
            key = account.next_item(self.game_running)
            if key:
                await self.import_item(account, key)
            if self.problems.pop(account.id, None):
                await self.changed()
            return key is not None
        except (ImmichError, Unreachable) as error:
            await self.hold(account, error)
            return False

    async def import_item(self, account: Account, key: str):
        item, loop = account.items[key], asyncio.get_running_loop()
        last = [0.0]

        def progress(step, sent, total):
            if self.stopping.is_set():
                raise Stopped
            fresh = self.activity.get("step") != step
            self.activity = {**self.activity, "step": step, "sent": sent, "total": total}
            if fresh or time.monotonic() - last[0] > 0.5:
                last[0] = time.monotonic()
                asyncio.run_coroutine_threadsafe(self.changed(), loop)

        self.activity = {"account": account.id, "key": key, "game": item.game, "kind": item.kind, "step": "check", "sent": 0, "total": 0}
        try:
            await self.changed()
            await asyncio.to_thread(account.import_item, key, progress)
            record = account.history.get(key, {})
            self.last[account.id] = {"game": item.game, "kind": item.kind, "status": account.status(key),
                                     "error": record.get("error", "")}
            self.log.info(f"{key}: {account.status(key)}" + (f", {record['error']}" if record.get("error") else ""))
        finally:
            self.activity = None
            await self.changed()

    def waiting(self, account: Account) -> bool:
        problem = self.problems.get(account.id)
        return bool(problem) and self.now() < problem["retry_at"] and not self.refresh_wanted

    async def hold(self, account: Account, error: Exception):
        """Pauses an account's imports. No status changes, and there's one notification."""
        kind = {KeyProblem: "key", Unreachable: "offline"}.get(type(error), "other")
        old = self.problems.get(account.id, {})
        same = old.get("kind") == kind
        tries = old["tries"] + 1 if same else 1
        message = str(error) if isinstance(error, (ImmichError, Unreachable)) else "Something unexpected went wrong."
        problem = {"kind": kind, "message": message, "tries": tries, "notified": same and old["notified"],
                   "retry_at": self.now() + OFFLINE_DELAYS[min(tries, len(OFFLINE_DELAYS)) - 1]}
        self.problems[account.id] = problem
        if tries == 1:
            self.log.warning(f"Imports are on hold: {error}")
        if not problem["notified"] and account.next_item(self.game_running):
            problem["notified"] = True
            await self.notify("notice", {"kind": kind, "message": message})
        await self.changed()

    async def changed(self):
        await self.notify("state", self.state())

    # --- What the interface asks for

    def state(self) -> dict:
        account = self.current
        if not account:
            return {"account": None}
        problem = self.problems.get(account.id)
        version = account.version
        # After an account switch, the last import may still be finishing for the other account.
        activity = self.activity if self.activity and self.activity["account"] == account.id else None
        return {
            "account": account.id, "name": self.names[account.id], "signedIn": account.signed_in, "ready": account.settings["ready"],
            "server": account.settings["server"], "albums": account.settings["albums"],
            "auto": account.settings["auto"], "checked": account.refreshed is not None, "settling": len(account.unfinished),
            "counts": account.counts(), "queued": len(account.queue), "activity": activity,
            "last": self.last.get(account.id),
            "problem": {k: problem[k] for k in ("kind", "message")} if problem else None,
            "warnings": [f"The album {name} is no longer in Immich or can't be added to."
                         for name in account.albums_missing]
            + ([f"ImmichDeck is only tested with Immich {TESTED_MAJOR}."]
               if version and version["major"] != TESTED_MAJOR else []),
        }

    def active(self) -> Account:
        if not self.current:
            raise ImmichError("Steam hasn't said which account is signed in yet.")
        return self.current

    async def set_steam(self, steam_id: str, game_running: bool):
        """The interface reports this at start and whenever either one changes."""
        self.game_running = game_running
        account_id = None
        if re.fullmatch(r"\d+", steam_id or "") and int(steam_id):
            number = int(steam_id)
            account_id = str(number - steam.STEAM_ID_BASE if number >= steam.STEAM_ID_BASE else number)
        if account_id is None:
            self.current = None
        elif not self.current or self.current.id != account_id:
            folder = steam.find_steam(self.home)
            if not folder:
                raise ImmichError("Steam's folder wasn't found.")
            if account_id not in self.accounts:
                self.accounts[account_id] = Account(folder, account_id, self.data / account_id, self.temp, self.now)
            self.names[account_id] = steam.account_name(folder, account_id)
            self.current = self.accounts[account_id]
            self.refresh_wanted = True
        self.wake.set()
        await self.changed()

    async def check_server(self, address: str) -> dict:
        client, version = await asyncio.to_thread(Immich.connect, address)
        features = await asyncio.to_thread(client.call, "GET", "/server/features")
        return {"server": client.base, "version": "{major}.{minor}.{patch}".format(**version),
                "tested": version["major"] == TESTED_MAJOR, "encrypted": client.base.startswith("https://"),
                "passwordLogin": features["passwordLogin"], "permissions": PERMISSIONS}

    async def sign_in(self, server: str, email: str, password: str):
        """`server` is the address that check_server returned."""
        account = self.active()
        key = await asyncio.to_thread(Immich(server).create_key, email, password, f"ImmichDeck {self.device}")
        await self.use_key(server, key, account)

    async def use_key(self, server: str, key: str, account: Account | None = None):
        account = account or self.active()
        key = key.strip()
        if not re.fullmatch(r"[!-~]+", key):
            raise ImmichError("That doesn't look like an API key.")
        await asyncio.to_thread(account.sign_in, server, key)
        self.problems.pop(account.id, None)
        self.refresh_wanted = True
        self.wake.set()
        await self.changed()

    async def sign_out(self):
        self.active().sign_out()
        await self.changed()

    async def get_albums(self) -> list[dict]:
        account = self.active()
        return await asyncio.to_thread(lambda: account.client().albums(account.settings["user"]))

    async def set_albums(self, albums: list[dict]):
        account = self.active()
        account.save_settings(albums=[{"id": str(a["id"]), "name": str(a["name"])} for a in albums])
        account.albums_missing = []
        await self.changed()

    async def set_auto(self, mode: str):
        if mode not in MODES:
            raise ImmichError("Unknown auto-import mode.")
        self.active().save_settings(auto=mode)
        self.wake.set()
        await self.changed()

    async def finish_setup(self, import_existing: bool):
        self.active().finish_setup(import_existing)
        self.wake.set()
        await self.changed()

    async def start_import(self, choose) -> int:
        """`choose` queues items on an account and returns how many."""
        count = choose(self.active())
        self.refresh_wanted = True  # check for changes in Immich right before importing
        self.wake.set()
        await self.changed()
        return count

    async def thumbnail(self, key: str) -> str:
        """A picture for the selector as a data URL, or an empty string."""
        item = self.active().items.get(key)
        if not item:
            return ""
        async with self.thumbnails:
            picture = await asyncio.to_thread(media.thumbnail, item)
        return "data:image/jpeg;base64," + base64.b64encode(picture).decode() if picture else ""

    async def refresh(self):
        self.refresh_wanted = True
        self.wake.set()
