"""Reads what a clip's own metadata says about its times, to check the plugin's assumptions.

The formats aren't documented. They were worked out by other projects, so every value is
treated as optional, and the plugin itself doesn't rely on any of this.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from immichdeck.steam import CLIP, STEAM_ID_BASE, dig, read_vdf, sessions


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
class ClipFacts:
    """What a clip's own metadata says, to compare with the time in its folder name."""
    stamp: str
    changed: float  # newest change to any file in the folder
    start: float | None = None
    end: float | None = None
    length: float | None = None
    parts: list[str] = field(default_factory=list)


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
