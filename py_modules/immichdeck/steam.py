"""Reads Steam's screenshots and clips. Opens files for reading only, never changes any.

stream_files(), join_stream() and the shortcut IDs in read_shortcuts() are adapted from DeckClip
(https://github.com/lreyes9065/deck-clip), MIT, Copyright (c) 2026 Luis Reyes.
See THIRD_PARTY_NOTICES.md.
"""
import re
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import appinfo

STEAM_ID_BASE = 76561197960265728
SCREENSHOT = re.compile(r"^(\d{14})_\d+\.")
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".jxl", ".bmp"}
CLIP = re.compile(r"^clip_(\d+)_(\d{8})_(\d{6})")
_cache = {}


def parse_vdf(text: str) -> dict:
    """Parses Steam's text config format. Keys become lowercase, since Steam's casing varies."""
    root, stack = {}, []
    node, key = root, None
    for m in re.finditer(r'"((?:\\.|[^"\\])*)"|([{}])|//[^\n]*', text):
        string, brace = m.groups()
        if brace == "{":
            child = node.setdefault((key or "").lower(), {})
            stack.append(node)
            node, key = (child if isinstance(child, dict) else {}), None
        elif brace == "}":
            node, key = (stack.pop() if stack else root), None
        elif string is not None:
            value = re.sub(r"\\(.)", lambda e: {"n": "\n", "t": "\t"}.get(e[1], e[1]), string)
            if key is None:
                key = value
            else:
                node[key.lower()] = value
                key = None
    return root


def cached(path: Path, parse) -> dict:
    """Parses a file, or reuses the last result if the file hasn't changed since."""
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if _cache.get(path, (None,))[0] != stamp:
            _cache[path] = stamp, parse(path.read_bytes())
        return _cache[path][1]
    except OSError:
        return {}
    except (ValueError, struct.error):
        return _cache.get(path, (None, {}))[1]  # Steam may be in the middle of writing it


def read_vdf(path: Path) -> dict:
    return cached(path, lambda data: parse_vdf(data.decode("utf-8", "replace")))


def dig(node, *keys):
    for key in keys:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    return node


def parse_binary_vdf(data: bytes, pos: int = 0) -> tuple[dict, int]:
    """Parses the binary format of shortcuts.vdf."""
    def string(pos):
        end = data.index(b"\0", pos)
        return data[pos:end].decode("utf-8", "replace"), end + 1

    node = {}
    while pos < len(data):
        kind, pos = data[pos], pos + 1
        if kind == 8:
            break
        key, pos = string(pos)
        if kind == 0:
            value, pos = parse_binary_vdf(data, pos)
        elif kind == 1:
            value, pos = string(pos)
        elif kind == 2:
            value, pos = struct.unpack_from("<I", data, pos)[0], pos + 4
        elif kind == 7:
            value, pos = struct.unpack_from("<Q", data, pos)[0], pos + 8
        else:
            raise ValueError(f"unknown value type {kind}")
        node[key.lower()] = value
    return node, pos


@dataclass
class Item:
    kind: str  # "screenshot" or "clip"
    path: Path
    game_id: str
    taken: datetime
    game: str
    note: str = ""  # why the date didn't come from screenshots.vdf
    warning: str = ""

    @property
    def filename(self) -> str:
        """The name in Immich, which is also the ID that later runs match on."""
        name = f"{self.game_id}_{self.path.name}" if self.kind == "screenshot" \
            else self.path.name.removeprefix("clip_") + ".mp4"
        return "steam_" + re.sub(r'[\x00-\x1f"\\/]', "_", name)

    def fingerprint(self) -> tuple:
        """Changes for as long as Steam is still writing the item."""
        files = [self.path] if self.path.is_file() else [p for p in self.path.rglob("*") if p.is_file()]
        stats = [p.stat() for p in files]
        return len(stats), sum(s.st_size for s in stats), max((s.st_mtime_ns for s in stats), default=0)


def as_utc(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)


def as_local(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%d%H%M%S").astimezone()


def find_steam(home: Path) -> Path | None:
    for candidate in (".local/share/Steam", ".steam/steam",
                      ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
        if (home / candidate / "userdata").is_dir():
            return (home / candidate).resolve()
    return None


def account_name(steam: Path, account: str) -> str:
    """The name that Steam shows for an account, or an empty string."""
    users = dig(read_vdf(steam / "config/loginusers.vdf"), "users")
    return dig(users, str(int(account) + STEAM_ID_BASE)).get("personaname", "")


class Library:
    """One Steam account's screenshots and clips."""

    def __init__(self, steam: Path, account: str):
        self.steam = steam
        self.user = steam / "userdata" / account
        self.shots_vdf = next((v for k, v in read_vdf(self.user / "760/screenshots.vdf").items()
                               if k == "screenshots"), {})
        self.shortcuts = self.read_shortcuts()
        self.names: dict[str, str] = {}
        self.recording_settings = self.read_recording_settings()

    def read_shortcuts(self) -> dict[int, str]:
        """{32-bit app ID: name} for the games added to Steam by hand."""
        data = cached(self.user / "config/shortcuts.vdf", lambda data: parse_binary_vdf(data)[0])
        return {s["appid"]: s.get("appname", "") for s in dig(data, "shortcuts").values()
                if isinstance(s, dict) and s.get("appid")}

    def read_recording_settings(self) -> dict:
        config = read_vdf(self.user / "config/localconfig.vdf")
        for top in config.values():
            if found := dig(top, "gamerecording"):
                return found
        return {}

    def recording_folder(self) -> tuple[Path, bool]:
        """Returns (folder, whether it's a custom one)."""
        default = self.user / "gamerecordings"
        custom = self.recording_settings.get("backgroundrecordpath")
        if custom and Path(custom).resolve() != default.resolve():
            return Path(custom), True
        return default, False

    def id_form(self, game_id: str) -> tuple[str, str]:
        """Returns (how the ID is written, shortcut name). Steam writes shortcut IDs 3 ways."""
        number = int(game_id)
        if number in self.shortcuts:
            return "a shortcut's 32-bit app ID", self.shortcuts[number]
        if number >> 32:
            name = self.shortcuts.get(number >> 32, "")
            return "a shortcut's 64-bit game ID", name
        for app_id, name in self.shortcuts.items():
            if number > 0xFFFF and app_id & 0xFFFFFF == number:
                return "a shortcut ID cut to 24 bits", name
        if number >> 31:
            return "a shortcut's 32-bit app ID", ""  # high bit set, but no longer in Steam
        return "a Steam app ID", ""

    def game_name(self, game_id: str) -> str:
        if game_id not in self.names:
            self.names[game_id] = self.look_up_name(game_id)
        return self.names[game_id]

    def look_up_name(self, game_id: str) -> str:
        if name := self.id_form(game_id)[1]:
            return name
        names = dig(self.shots_vdf, "shortcutnames")
        if name := names.get(game_id) if isinstance(names, dict) else None:
            return name
        folders = [self.steam / "steamapps"]
        for entry in dig(read_vdf(folders[0] / "libraryfolders.vdf"), "libraryfolders").values():
            if isinstance(entry, dict) and entry.get("path"):
                folders.append(Path(entry["path"]) / "steamapps")
        for folder in folders:
            manifest = read_vdf(folder / f"appmanifest_{game_id}.acf")
            if name := dig(manifest, "appstate").get("name"):
                return name
        return appinfo.name(self.steam / "appcache/appinfo.vdf", int(game_id)) or f"Steam app {game_id}"

    def creation_times(self) -> dict[str, int]:
        """{"<game>/screenshots/<file>": Unix time} from screenshots.vdf."""
        times = {}
        for group in self.shots_vdf.values():
            for shot in group.values() if isinstance(group, dict) else ():
                if isinstance(shot, dict) and shot.get("filename"):
                    created = shot.get("creation", "")
                    times[shot["filename"].replace("\\", "/")] = int(created) if created.isdigit() else 0
        return times

    def screenshots(self) -> list[Item]:
        """Newest first. Anything Steam lists or that looks like a picture is included."""
        times, items = self.creation_times(), []
        remote = self.user / "760/remote"
        stereo = {shot["vrfilename"] for group in self.shots_vdf.values() if isinstance(group, dict)
                  for shot in group.values() if isinstance(shot, dict) and shot.get("vrfilename")}
        for path in remote.glob("*/screenshots/*"):
            name, game_id = path.relative_to(remote).as_posix(), path.parts[-3]
            if not game_id.isdigit() or path.suffix.lower() not in IMAGES or name in stereo or not path.is_file():
                continue
            warning, created = "", times.get(name)
            note = "" if created else "no creation time" if created == 0 else "not in screenshots.vdf"
            if created:
                taken = datetime.fromtimestamp(created).astimezone()
            elif not (taken := self.date_in_name(path.name)):
                taken = datetime.fromtimestamp(int(path.stat().st_mtime)).astimezone()
                warning = "Steam has no date for this screenshot, so its file date was used. It may be wrong."
            items.append(Item("screenshot", path, game_id, taken, self.game_name(game_id), note, warning))
        return sorted(items, key=lambda i: i.taken, reverse=True)

    @staticmethod
    def date_in_name(name: str) -> datetime | None:
        try:
            return as_local(SCREENSHOT.match(name)[1])
        except (TypeError, ValueError):
            return None

    def clips(self) -> list[Item]:
        """Newest first. The time in a folder's name is UTC, and is when the clip was saved."""
        items = []
        for path in (self.recording_folder()[0] / "clips").glob("clip_*"):
            if not (m := CLIP.match(path.name)) or not is_complete(path):
                continue
            try:
                taken = as_utc(m[2] + m[3]).astimezone()
            except ValueError:
                continue
            items.append(Item("clip", path, m[1], taken, self.game_name(m[1])))
        return sorted(items, key=lambda i: i.taken, reverse=True)

    def skipped(self) -> list[str]:
        """What screenshots() and clips() leave out, so that nothing is dropped silently."""
        folder = self.recording_folder()[0]
        clips = {c.path for c in self.clips()}
        shots = {s.path for s in self.screenshots()}
        notes = [f"clip folder {p.name}: " + ("unfinished" if CLIP.match(p.name) else "unknown name")
                 for p in sorted(folder.glob("clips/*")) if p.is_dir() and p not in clips]
        notes += [f"screenshot file {p.name}: not a picture type Immich takes"
                  for p in sorted(self.user.glob("760/remote/*/screenshots/*")) if p.is_file() and p not in shots]
        if unsaved := sum(p.is_dir() for p in folder.glob("video/*")):
            notes.append(f"{unsaved} background or manual recordings that weren't saved as clips (out of scope)")
        return notes


def is_complete(clip: Path) -> bool:
    """Whether every recording session in a clip has its index file, which Steam writes last."""
    parts = [p for p in clip.glob("video/*") if p.is_dir()]
    return bool(parts) and all((p / "session.mpd").is_file() for p in parts)


def sessions(clip: Path) -> list[Path]:
    """A clip's recording sessions in the order they were recorded (their names end in the time)."""
    return sorted(clip.glob("video/*/session.mpd"), key=lambda p: p.parent.name.split("_")[-2:])


def is_whole(piece: Path) -> bool:
    """Whether an MP4 piece is as long as its own headers say, so wasn't cut off."""
    size, pos = piece.stat().st_size, 0
    with piece.open("rb") as file:
        while pos < size:
            file.seek(pos)
            header = file.read(16)
            length = int.from_bytes(header[:4], "big")
            if length == 1:
                length = int.from_bytes(header[8:16], "big")
            if length < 8:
                return False
            pos += length
    return size > 0 and pos == size


def stream_files(session: Path) -> list[list[Path]]:
    """Each stream's init file and pieces in numeric order. Raises ValueError if any are damaged."""
    streams, ends = [], []
    for init in sorted(session.parent.glob("init-stream*.m4s")):
        number = init.stem.removeprefix("init-stream")
        pieces = sorted((int(p.stem.rsplit("-", 1)[1]), p)
                        for p in session.parent.glob(f"chunk-stream{number}-*.m4s"))
        numbers = [n for n, _ in pieces]
        if not numbers or numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            raise ValueError("part of the recording is missing")
        files = [init, *(p for _, p in pieces)]
        if not all(map(is_whole, files)):
            raise ValueError("part of the recording is cut off")
        streams.append(files)
        ends.append(numbers[-1])
    if not streams or max(ends) - min(ends) > 1:
        raise ValueError("part of the recording is missing")
    return streams


def join_stream(files: list[Path], target: Path, check=lambda: None):
    """Calls `check` as it goes, which can raise to stop early."""
    with target.open("xb") as output:
        for path in files:
            check()
            with path.open("rb") as source:
                while block := source.read(1024 * 1024):
                    output.write(block)
