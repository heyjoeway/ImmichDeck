"""Reads Steam's screenshots and clips. Opens files for reading only, never changes any.

join_stream() and the shortcut IDs in read_shortcuts() are adapted from DeckClip
(https://github.com/lreyes9065/deck-clip), MIT, Copyright (c) 2026 Luis Reyes.
See THIRD_PARTY_NOTICES.md.
"""
import json
import re
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

STEAM_ID_BASE = 76561197960265728
SCREENSHOT = re.compile(r"^(\d{14})_\d+\.(jpe?g|png|webp|avif)$", re.I)
CLIP = re.compile(r"^clip_(\d+)_(\d{8})_(\d{6})")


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


def read_vdf(path: Path) -> dict:
    try:
        return parse_vdf(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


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


def parse_protobuf(data: bytes) -> dict[int, list]:
    """Returns {field number: [values]}. Nested messages stay as bytes."""
    def varint(pos):
        value = shift = 0
        while True:
            byte = data[pos]
            value |= (byte & 0x7F) << shift
            pos, shift = pos + 1, shift + 7
            if byte < 0x80:
                return value, pos

    fields, pos = {}, 0
    while pos < len(data):
        tag, pos = varint(pos)
        kind = tag & 7
        if kind == 0:
            value, pos = varint(pos)
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            value, pos = int.from_bytes(data[pos:pos + size], "little"), pos + size
        elif kind == 2:
            size, pos = varint(pos)
            value, pos = data[pos:pos + size], pos + size
        else:
            raise ValueError(f"unknown wire type {kind}")
        fields.setdefault(tag >> 3, []).append(value)
    return fields


@dataclass
class Item:
    kind: str  # "screenshot" or "clip"
    path: Path
    game_id: str
    taken: datetime | None = None
    game: str = ""
    note: str = ""

    @property
    def filename(self) -> str:
        """The name in Immich, which is also the ID that later runs match on."""
        if self.kind == "screenshot":
            return f"steam_{self.game_id}_{self.path.name}"
        _, date, time = CLIP.match(self.path.name).groups()
        return f"steam_{self.game_id}_{date}_{time}.mp4"


@dataclass
class ClipFacts:
    """What a clip's own metadata says, to compare with the time in its folder name."""
    stamp: str
    changed: float  # newest change to any file in the folder
    start: float | None = None
    end: float | None = None
    length: float | None = None
    parts: list[str] = field(default_factory=list)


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


def accounts(steam: Path) -> list[str]:
    """The IDs of every Steam account that has been used on this device."""
    return sorted(p.name for p in (steam / "userdata").iterdir()
                  if p.is_dir() and p.name.isdigit() and p.name != "0")


def current_account(steam: Path) -> tuple[str | None, str]:
    """Returns (the account ID that was signed in last, how that was worked out)."""
    known = accounts(steam)
    users = {str(int(steam_id) - STEAM_ID_BASE): user
             for steam_id, user in dig(read_vdf(steam / "config/loginusers.vdf"), "users").items()
             if steam_id.isdigit() and isinstance(user, dict)}
    for account, user in users.items():
        if user.get("mostrecent") == "1" and account in known:
            return account, "marked as most recent in loginusers.vdf"
    if len(known) == 1:
        return known[0], "the only account on this device"

    def last_used(account):
        try:
            return (steam / "userdata" / account / "config/localconfig.vdf").stat().st_mtime
        except OSError:
            return 0
    if known and last_used(newest := max(known, key=last_used)):
        return newest, "its settings changed last"
    return None, ""


class Library:
    """One Steam account's screenshots and clips."""

    def __init__(self, steam: Path, account: str):
        self.steam = steam
        self.user = steam / "userdata" / account
        self.shots_vdf = next((v for k, v in read_vdf(self.user / "760/screenshots.vdf").items()
                               if k == "screenshots"), {})
        self.shortcuts = self.read_shortcuts()
        self.recording_settings = self.read_recording_settings()

    def read_shortcuts(self) -> dict[int, str]:
        """{32-bit app ID: name} for the games added to Steam by hand."""
        try:
            data, _ = parse_binary_vdf((self.user / "config/shortcuts.vdf").read_bytes())
        except (OSError, ValueError, struct.error):
            return {}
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
        return f"Steam app {game_id}"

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
        times, items = self.creation_times(), []
        remote = self.user / "760/remote"
        for path in remote.glob("*/screenshots/*"):
            if not (m := SCREENSHOT.match(path.name)) or not path.parts[-3].isdigit():
                continue
            created = times.get(path.relative_to(remote).as_posix())
            note = "" if created else "no creation time" if created == 0 else "not in screenshots.vdf"
            taken = datetime.fromtimestamp(created).astimezone() if created else as_local(m[1])
            items.append(Item("screenshot", path, path.parts[-3], taken, note=note))
        return sorted(items, key=lambda i: i.taken, reverse=True)

    def clips(self) -> list[Item]:
        """Newest first. The date is left for the caller, who has to pick the clock."""
        folder = self.recording_folder()[0] / "clips"
        items = [Item("clip", path, m[1]) for path in folder.glob("clip_*")
                 if (m := CLIP.match(path.name)) and any(path.glob("video/*/session.mpd"))]
        return sorted(items, key=lambda i: CLIP.match(i.path.name).group(2, 3), reverse=True)

    def skipped(self) -> list[str]:
        """What screenshots() and clips() leave out, so that nothing is dropped silently."""
        folder = self.recording_folder()[0]
        clips = {c.path for c in self.clips()}
        shots = {s.path for s in self.screenshots()}
        notes = [f"clip folder {p.name}: " + ("no session.mpd" if CLIP.match(p.name) else "unknown name")
                 for p in sorted(folder.glob("clips/*")) if p.is_dir() and p not in clips]
        notes += [f"screenshot file {p.name}: unknown name or type"
                  for p in sorted(self.user.glob("760/remote/*/screenshots/*")) if p.is_file() and p not in shots]
        if unsaved := sum(p.is_dir() for p in folder.glob("video/*")):
            notes.append(f"{unsaved} background or manual recordings that weren't saved as clips (out of scope)")
        return notes


def clip_facts(clip: Path) -> ClipFacts:
    _, date, time = CLIP.match(clip.name).groups()
    facts = ClipFacts(date + time, max(p.stat().st_mtime for p in clip.rglob("*") if p.is_file()),
                      parts=[s.parent.name for s in sessions(clip)])
    try:
        # Field numbers were worked out by other projects, so treat every one as optional.
        top = parse_protobuf((clip / "clip.pb").read_bytes())
        session = parse_protobuf(top[1][0])
        facts.length = session[4][0] / 1000
        facts.start = session[3][0] + top.get(2, [0])[0] / 1000
        facts.end = facts.start + facts.length
        if not 1.6e9 < facts.start < 4e9:
            facts.start = facts.end = None
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        pass
    return facts


def timeline_clock(clip: Path) -> list[tuple[str, int]]:
    """[(time in a timeline's filename, the Unix time inside it)], which shows Steam's clock."""
    found = []
    for path in clip.glob("timelines/*.json"):
        m = re.search(r"_(?:\d+?)?(\d{8})_(\d{6})\.json$", path.name)
        try:
            data = {k.lower().replace("_", ""): v for k, v in json.loads(path.read_text()).items()}
            if m:
                found.append((m[1] + m[2], int(data["daterecorded"])))
        except (OSError, ValueError, KeyError, AttributeError):
            continue
    return found


def sessions(clip: Path) -> list[Path]:
    """A clip's recording sessions in the order they were recorded (their names end in the time)."""
    return sorted(clip.glob("video/*/session.mpd"), key=lambda p: p.parent.name.split("_")[-2:])


def stream_files(session: Path) -> list[list[Path]]:
    """Each stream's init file and chunks in numeric order. Raises if a chunk is missing."""
    streams = []
    for init in sorted(session.parent.glob("init-stream*.m4s")):
        number = init.stem.removeprefix("init-stream")
        chunks = sorted((int(p.stem.rsplit("-", 1)[1]), p)
                        for p in session.parent.glob(f"chunk-stream{number}-*.m4s"))
        numbers = [n for n, _ in chunks]
        if not numbers or numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            raise ValueError(f"{session.parent.name} has missing pieces in stream {number}")
        streams.append([init, *(p for _, p in chunks)])
    if not streams:
        raise ValueError(f"{session.parent.name} has no streams")
    return streams


def join_stream(files: list[Path], target: Path):
    with target.open("xb") as output:
        for path in files:
            with path.open("rb") as source:
                while block := source.read(1024 * 1024):
                    output.write(block)
