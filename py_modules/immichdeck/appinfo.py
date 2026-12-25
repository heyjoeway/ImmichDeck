"""Looks up the names of games that aren't installed, from Steam's cache of app details.

Adapted from DeckClip (MIT, see THIRD_PARTY_NOTICES.md). The format isn't documented, so
anything unexpected just means there's no name.
"""
import mmap
import struct
from pathlib import Path

MAGIC = b"\x29\x44\x56\x07"
_cache: dict[Path, tuple[tuple, dict[int, str]]] = {}


def name(path: Path, app_id: int) -> str:
    """The game's name, or an empty string. Only reads the file again once it has changed."""
    try:
        stat = path.stat()
        stamp = stat.st_mtime_ns, stat.st_size
        old, names = _cache.get(path, (None, {}))
        if old != stamp:
            names = {k: v for k, v in names.items() if v}  # look again for the ones not found
            _cache[path] = stamp, names
        if app_id not in names:
            names[app_id] = ""
            with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
                names[app_id] = find(data, app_id)
        return names[app_id]
    except (OSError, ValueError, IndexError, struct.error, RecursionError):
        return ""


def find(data, app_id: int) -> str:
    if data[:4] != MAGIC:
        return ""
    end = struct.unpack_from("<Q", data, 8)[0]  # the shared table of key names follows the apps
    position = 16
    while position + 8 <= end:
        found, size = struct.unpack_from("<II", data, position)
        position += 8
        if found == app_id:
            values, _ = read(data, position + 60, position + size, strings(data, end))
            title = values.get("appinfo", {}).get("common", {}).get("name", "")
            return title.strip() if isinstance(title, str) else ""
        if not found or not size:
            break
        position += size
    return ""


def strings(data, position: int) -> list[bytes]:
    count = struct.unpack_from("<I", data, position)[0]
    return data[position + 4:].split(b"\0", count)[:count]


def read(data, position: int, end: int, keys: list[bytes]) -> tuple[dict, int]:
    values = {}
    while position < end and data[position] != 8:
        kind = data[position]
        key = keys[struct.unpack_from("<I", data, position + 1)[0]].decode("utf-8", "replace")
        position += 5
        if kind == 0:
            values[key], position = read(data, position, end, keys)
        elif kind == 1:
            stop = data.find(b"\0", position, end)
            if stop < 0:
                raise ValueError("unfinished text")
            values[key], position = data[position:stop].decode("utf-8", "replace"), stop + 1
        elif kind in (2, 3, 4, 6):
            position += 4
        elif kind in (7, 10):
            position += 8
        else:
            raise ValueError("unknown type")
    return values, position + 1
