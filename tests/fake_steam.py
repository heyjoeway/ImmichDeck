"""Builds sample Steam folders."""
import functools
import hashlib
import struct
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ACCOUNT, OTHER = "12345", "999"
STEAM_ID = str(76561197960265728 + int(ACCOUNT))
OTHER_STEAM_ID = str(76561197960265728 + int(OTHER))
SHORTCUT = 0xD1234567
SHORTCUT_GAME = str((SHORTCUT << 32) | 0x02000000)


@functools.cache
def pieces() -> dict[str, bytes]:
    """A real 12-second recording, split the way Steam splits it."""
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x100:rate=30:duration=12",
            "-f", "lavfi", "-i", "sine=duration=12", "-c:v", "libx264", "-preset", "ultrafast", "-g", "90",
            "-keyint_min", "90", "-sc_threshold", "0", "-c:a", "aac", "-f", "dash", "-seg_duration", "3",
            "-init_seg_name", "init-stream$RepresentationID$.m4s",
            "-media_seg_name", "chunk-stream$RepresentationID$-$Number%05d$.m4s", f"{folder}/session.mpd"], check=True)
        return {p.name: p.read_bytes() for p in Path(folder).iterdir()}


class FakeSteam:
    def __init__(self, home: Path, account: str = ACCOUNT):
        self.root = home / ".local/share/Steam"
        self.user = self.root / "userdata" / account
        self.shots: list[tuple] = []
        self.user.mkdir(parents=True, exist_ok=True)
        self.write("config/shortcuts.vdf", b"\0shortcuts\0\0" + b"0\0" + b"\x02appid\0" + struct.pack("<I", SHORTCUT)
                   + b"\x01AppName\0Fate/stay & <night>\0" + b"\x08\x08\x08")
        self.write(self.root / "config/loginusers.vdf",
                   f'"users" {{ "{STEAM_ID}" {{ "PersonaName" "Player One" }} "{OTHER_STEAM_ID}" {{ "PersonaName" "Player Two" }} }}')
        self.write(self.root / "steamapps/libraryfolders.vdf", f'"libraryfolders" {{ "0" {{ "path" "{self.root}" }} }}')
        self.write(self.root / "steamapps/appmanifest_570.acf", '"AppState" { "appid" "570" "name" "Dota 2" }')

    def write(self, path, content) -> Path:
        path = self.user / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def screenshot(self, name="20261120032826_1.jpg", game="570", created=1795000000, content=None) -> str:
        """Returns the filename it should have in Immich. `created=None` leaves it off Steam's list."""
        self.write(f"760/remote/{game}/screenshots/{name}", content or f"picture {game} {name}")
        self.write(f"760/remote/{game}/screenshots/thumbnails/{name}", "small")
        if created is not None:
            self.shots.append((game, name, created))
        groups = "".join(f'"{g}" {{ "0" {{ "filename" "{g}/screenshots/{n}" "creation" "{c}" }} }}\n'
                         for g, n, c in self.shots)
        # Steam keeps one group for each game, but the reader only cares about the filenames.
        for i, (g, _, _) in enumerate(self.shots):
            groups = groups.replace(f'"{g}" {{ "0"', f'"group{i}" {{ "0"', 1)
        self.write("760/screenshots.vdf", f'"screenshots"\n{{\n{groups}}}')
        return f"steam_{game}_{name}"

    def clip(self, stamp="20261120_033846", game="570", sessions=1, folder=None) -> str:
        clip = f"{folder or self.user / 'gamerecordings'}/clips/clip_{game}_{stamp}"
        for n in range(sessions):
            for name, content in pieces().items():
                self.write(f"{clip}/video/bg_{game}_{n}/{name}", content)
        return f"steam_{game}_{stamp}.mp4"

    def custom_folder(self, path: Path):
        self.write("config/localconfig.vdf",
                   f'"UserLocalConfigStore" {{ "GameRecording" {{ "BackgroundRecordPath" "{path}" }} }}')

    def appinfo(self, names: dict[int, str]):
        """Steam's cache of app details, in the current binary format."""
        keys = [b"appinfo", b"common", b"name", b"appid"]
        body = b""
        for app_id, name in names.items():
            values = (b"\x00" + struct.pack("<I", 0) + b"\x02" + struct.pack("<II", 3, app_id)
                      + b"\x00" + struct.pack("<I", 1) + b"\x01" + struct.pack("<I", 2) + name.encode() + b"\0"
                      + b"\x08\x08\x08")
            body += struct.pack("<II", app_id, 60 + len(values)) + bytes(60) + values
        body += struct.pack("<I", 0)
        table = struct.pack("<I", len(keys)) + b"".join(k + b"\0" for k in keys)
        self.write(self.root / "appcache/appinfo.vdf",
                   b"\x29\x44\x56\x07" + struct.pack("<IQ", 1, 16 + len(body)) + body + table)

    def snapshot(self) -> dict:
        """Everything in Steam's folder, to check that nothing was changed."""
        return {str(p): (p.stat().st_mtime_ns, hashlib.sha1(p.read_bytes()).hexdigest() if p.is_file() else "")
                for p in self.root.rglob("*")}


def utc(*parts) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)
