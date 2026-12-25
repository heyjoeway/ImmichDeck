"""ImmichDeck's backend: connects the import engine to Decky and to the interface."""
import socket
from pathlib import Path

import decky

from immichdeck.engine import Engine


class Plugin:
    async def _main(self):
        self.engine = Engine(
            home=Path(decky.DECKY_USER_HOME), data=Path(decky.DECKY_PLUGIN_SETTINGS_DIR),
            temp=Path(decky.DECKY_PLUGIN_RUNTIME_DIR, "clips"), device=socket.gethostname(),
            notify=decky.emit, log=decky.logger)
        await self.engine.run()

    async def _unload(self):
        self.engine.stop()

    # Steam's state, which only the interface can see
    async def set_steam(self, steam_id: str, game_running: bool):
        await self.engine.set_steam(steam_id, game_running)

    # Setup
    async def check_server(self, address: str) -> dict:
        return await self.engine.check_server(address)

    async def sign_in(self, server: str, email: str, password: str):
        await self.engine.sign_in(server, email, password)

    async def use_key(self, server: str, key: str):
        await self.engine.use_key(server, key)

    async def sign_out(self):
        await self.engine.sign_out()

    async def get_albums(self) -> list[dict]:
        return await self.engine.get_albums()

    async def set_albums(self, albums: list[dict]):
        await self.engine.set_albums(albums)

    async def set_auto(self, mode: str):
        await self.engine.set_auto(mode)

    async def finish_setup(self, import_existing: bool):
        await self.engine.finish_setup(import_existing)

    # Panel and selector
    async def get_state(self) -> dict:
        return self.engine.state()

    async def get_items(self) -> list[dict]:
        return self.engine.active().list_items()

    async def get_thumbnail(self, key: str) -> str:
        return await self.engine.thumbnail(key)

    async def refresh(self):
        await self.engine.refresh()

    async def import_new(self) -> int:
        return await self.engine.start_import(lambda account: account.import_new())

    async def import_missing(self) -> int:
        return await self.engine.start_import(lambda account: account.import_missing())

    async def import_items(self, keys: list[str]) -> int:
        return await self.engine.start_import(lambda account: account.enqueue(keys))
