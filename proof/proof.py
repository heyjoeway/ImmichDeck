#!/usr/bin/env python3
"""ImmichDeck milestone 1: imports one Steam screenshot and one clip into Immich v3.

    python3 proof/proof.py inspect    answers the questions about Steam's files, no network
    python3 proof/proof.py import     does the same, then imports and checks both items

Steam's files are only ever read. The password is asked for in this terminal and is never
shown, logged or saved. The API key it's swapped for is deleted from Immich at the end.
"""
import argparse
import hashlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
from collections import Counter
from datetime import datetime, timedelta, timezone
from getpass import getpass
from pathlib import Path
from xml.sax.saxutils import escape

import steam
from immich import PERMISSIONS, Immich, ImmichError


class Stop(Exception):
    """Ends the script with a message instead of a traceback."""


def show_time(when: datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M:%S %z")


# --- Steam -------------------------------------------------------------------------------

def pick_clock(clips: list[steam.Item]) -> tuple[str, list[str]]:
    """Works out whether clip folder names use UTC or local time, and which moment they mark.

    Each clip's own metadata has a Unix time. Whichever reading of the folder name lands
    closer to it wins, so nothing is assumed about Steam or this device's time zone.
    """
    votes, sources, from_start, from_end, same_zone = Counter(), Counter(), [], [], 0
    for clip in clips:
        facts = steam.clip_facts(clip.path)
        utc, local = steam.as_utc(facts.stamp).timestamp(), steam.as_local(facts.stamp).timestamp()
        if abs(utc - local) < 60:
            same_zone += 1
            continue
        known = facts.end or facts.changed
        clock, stamp = ("UTC", utc) if abs(utc - known) < abs(local - known) else ("local", local)
        votes[clock] += 1
        sources["clip.pb" if facts.end else "file times"] += 1
        if facts.end:
            from_start.append(stamp - facts.start)
            from_end.append(stamp - facts.end)

    lines = [f"Folder time fits UTC for {votes['UTC']} clips and local time for {votes['local']}"
             + (f" (judged by {', '.join(f'{k}: {v}' for k, v in sources.items())})" if votes else "")]
    if same_zone:
        lines.append(f"{same_zone} clips can't tell, because local time was UTC then")
    if from_start:
        lines.append(f"Folder time minus clip start: {spread(from_start)}")
        lines.append(f"Folder time minus clip end:   {spread(from_end)}")
    stamps = [pair for clip in clips for pair in steam.timeline_clock(clip.path)]
    if stamps:
        matches = sum(abs(steam.as_utc(stamp).timestamp() - unix) < 5 for stamp, unix in stamps)
        lines.append(f"Timeline filenames match UTC for {matches} of {len(stamps)}")
    return ("local" if votes["local"] > votes["UTC"] else "UTC"), lines


def spread(seconds: list[float]) -> str:
    values = sorted(seconds)
    return f"{values[len(values) // 2]:+.0f}s typical, {values[0]:+.0f}s to {values[-1]:+.0f}s"


def forms(library: steam.Library, items: list[steam.Item]) -> str:
    counts = Counter(library.id_form(i.game_id)[0] for i in {i.game_id: i for i in items}.values())
    return ", ".join(f"{n} {'game' if n == 1 else 'games'} using {form}" for form, n in counts.items()) or "none"


def inspect(library: steam.Library, reason: str) -> tuple[list[steam.Item], list[steam.Item]]:
    print("\nWhat Steam's files show (safe to share: no account or server details, but it names your games)")
    shots, clips = library.screenshots(), library.clips()
    print(f"Reading 1 of {len(steam.accounts(library.steam))} Steam accounts on this device ({reason})")
    if not shots and not clips:
        print("This account has no screenshots or clips. If that's wrong, pick another with --account.")

    clock, lines = pick_clock(clips)
    for clip in clips:
        read = steam.as_utc if clock == "UTC" else steam.as_local
        clip.taken = read("".join(steam.CLIP.match(clip.path.name).group(2, 3))).astimezone()

    print(f"\nFound {len(shots)} screenshots and {len(clips)} clips:")
    for item in shots + clips:
        length = steam.clip_facts(item.path).length if item.kind == "clip" else None
        print(f"   {item.kind:<10}  {show_time(item.taken)}  {library.game_name(item.game_id)}"
              + (f", {length:.0f}s" if length else "") + f"  ({item.path.name})")
    if skipped := library.skipped():
        print("Not included:")
        for note in skipped:
            print(f"   {note}")
    print(f"\n1. Clip folder time: {len(clips)} clips")
    for line in lines:
        print(f"   {line}")

    print(f"\n2. Screenshot dates: {len(shots)} screenshots")
    for name, group in (("Steam games", [s for s in shots if library.id_form(s.game_id)[0] == "a Steam app ID"]),
                        ("Non-Steam games", [s for s in shots if library.id_form(s.game_id)[0] != "a Steam app ID"])):
        missing = Counter(s.note for s in group if s.note)
        print(f"   {name}: {len(group) - missing.total()} of {len(group)} have a creation time"
              + "".join(f", {n} {note}" for note, n in missing.items()))
    off = [s.taken.timestamp() - steam.as_local(s.path.name[:14]).timestamp() for s in shots if not s.note]
    if off:
        print(f"   Creation time minus filename read as local time: {spread(off)}")

    folder, custom = library.recording_folder()
    print(f"\n3. Recordings folder: {'custom' if custom else 'default'}, "
          f"{'found' if folder.is_dir() else 'missing'}")
    print("   Settings under GameRecording in localconfig.vdf: "
          + (", ".join(sorted(library.recording_settings)) or "none"))
    if folder.is_dir():
        print("   Folders inside: " + (", ".join(sorted(
            re.sub(r"\d{5,}", "<number>", p.name) for p in folder.iterdir() if p.is_dir())) or "none"))

    print("\n4. Game IDs")
    print(f"   Screenshots: {forms(library, shots)}")
    print(f"   Clips:       {forms(library, clips)}")
    shared = {library.game_name(s.game_id) for s in shots if library.id_form(s.game_id)[0] != "a Steam app ID"} \
        & {library.game_name(c.game_id) for c in clips if library.id_form(c.game_id)[0] != "a Steam app ID"}
    print(f"   Non-Steam games with both kinds: {len(shared)}")
    for name in sorted(shared)[:3]:
        ids = {kind: next(i.game_id for i in items if library.game_name(i.game_id) == name)
               for kind, items in (("screenshot", shots), ("clip", clips))}
        print(f"     {name}: screenshot {ids['screenshot']}, clip {ids['clip']}")

    print(f"\n7. ffmpeg: {ffmpeg_version() or 'not found'}")
    return shots, clips


# --- Clips -------------------------------------------------------------------------------

def ffmpeg_version() -> str | None:
    if not (path := shutil.which("ffmpeg")):
        return None
    first = subprocess.run([path, "-version"], capture_output=True, text=True).stdout.split("\n")[0]
    return f"{path}, {first.removeprefix('ffmpeg version ').split(' Copyright')[0]}"


def ffmpeg(*arguments):
    result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *map(str, arguments)],
                            capture_output=True, text=True)
    if result.returncode:
        raise Stop(f"ffmpeg failed: {result.stderr.strip()[-500:]}")


def make_mp4(clip: Path, taken: datetime, folder: Path) -> Path:
    """Repackages a clip as one MP4 without re-encoding. Writes only inside `folder`."""
    date = ["-metadata", f"creation_time={taken.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"]
    # bitexact leaves ffmpeg's version out of the file.
    output = ["-c", "copy", "-fflags", "+bitexact", *date, "-movflags", "+faststart"]
    parts = []
    for n, session in enumerate(steam.sessions(clip)):
        inputs, maps = [], []
        for i, files in enumerate(steam.stream_files(session)):
            stream = folder / f"{n}-{i}.m4s"
            steam.join_stream(files, stream)
            inputs += ["-i", stream]
            maps += ["-map", i]
        part = folder / f"part{n}.mp4"
        # Clips are cut from longer recordings, so their streams start at different non-zero
        # times. copyts keeps that difference, which keeps sound and picture in step.
        ffmpeg("-copyts", *inputs, *maps, "-avoid_negative_ts", "make_zero", *output, part)
        parts.append(part)
        for i in range(len(maps) // 2):
            (folder / f"{n}-{i}.m4s").unlink()
    if len(parts) == 1:
        return parts[0]
    playlist = folder / "parts.txt"
    playlist.write_text("".join(f"file '{p.name}'\n" for p in parts))
    joined = folder / "joined.mp4"
    ffmpeg("-f", "concat", "-i", playlist, "-map", "0", *output, joined)
    return joined


def sha1(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha1").hexdigest()


def prepare_clip(clip: steam.Item, folder: Path) -> Path:
    size = sum(p.stat().st_size for p in clip.path.rglob("*.m4s"))
    free = shutil.disk_usage(folder).free
    if free < size * 3:  # this proof keeps two copies, to compare them
        raise Stop(f"The clip needs {size * 3 / 1e9:.1f} GB free in {folder.parent}, which has {free / 1e9:.1f} GB.")
    made = []
    for name in ("first", "second"):
        (folder / name).mkdir()
        started = time.monotonic()
        try:
            made.append(make_mp4(clip.path, clip.taken, folder / name))
        except ValueError as error:
            raise Stop(f"The clip is damaged: {error}. Nothing was uploaded.") from None
        seconds = time.monotonic() - started
    same = sha1(made[0]) == sha1(made[1])
    print(f"\n6. Repackaged the clip twice: {'identical files' if same else 'DIFFERENT files'}")
    length = steam.clip_facts(clip.path).length
    print(f"   {made[0].stat().st_size / 1e6:.0f} MB in {seconds:.1f}s, {len(steam.sessions(clip.path))} session(s), "
          f"MP4 is {duration(made[0]):.1f}s" + (f", Steam says {length:.1f}s" if length else ""))
    return made[0]


def duration(path: Path) -> float:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                             str(path)], capture_output=True, text=True)
    return float(result.stdout.strip() or 0)


# --- Immich ------------------------------------------------------------------------------

def sidecar(item: steam.Item) -> str:
    """The XMP file that gives Immich the date, tag and description."""
    def clean(text):
        return escape(re.sub(r"[\x00-\x1f]", "", text))
    # Immich splits tags at every slash, so one in a game's name would make an extra level.
    tag, name = clean(f"Steam/{item.game.replace('/', '-')}"), clean(item.game)
    return f"""<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:exif="http://ns.adobe.com/exif/1.0/"
    xmlns:tiff="http://ns.adobe.com/tiff/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:digiKam="http://www.digikam.org/ns/1.0/"
    exif:DateTimeOriginal="{item.taken.isoformat(timespec='seconds')}">
   <dc:description><rdf:Alt><rdf:li xml:lang="x-default">{name}</rdf:li></rdf:Alt></dc:description>
   <tiff:ImageDescription><rdf:Alt><rdf:li xml:lang="x-default">{name}</rdf:li></rdf:Alt></tiff:ImageDescription>
   <digiKam:TagsList><rdf:Seq><rdf:li>{tag}</rdf:li></rdf:Seq></digiKam:TagsList>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def ask(question: str) -> str:
    return input(question).strip()


def sign_in(server: Immich) -> tuple[str, str]:
    """Swaps a password for a limited key. Returns (user ID, key ID).

    The session is kept in memory so the key can be deleted at the end. The plugin will end
    the session here instead and keep the key.
    """
    if not server.json("GET", "/server/features")["passwordLogin"]:
        raise Stop("This server has password sign-in turned off, so this script can't sign in.")
    if not server.encrypted:
        print("This address uses plain HTTP, so your password would cross the network unencrypted.")
        if ask("Send it anyway? [y/N] ").lower() != "y":
            raise Stop("Nothing was sent.")
    email = ask("Immich email: ")
    try:
        login = server.json("POST", "/auth/login", {"email": email, "password": getpass("Immich password (hidden): ")})
    except ImmichError as error:
        raise Stop("Immich didn't accept that email and password." if error.status == 401 else str(error)) from None
    session = {"Authorization": f"Bearer {login['accessToken']}"}
    server.session = session
    key = server.json("POST", "/api-keys", {
        "name": f"ImmichDeck proof {socket.gethostname()}", "permissions": PERMISSIONS}, auth=session)
    server.auth = {"x-api-key": key["secret"]}
    return login["userId"], key["id"]


def sign_out(server: Immich, key_id: str | None):
    session = getattr(server, "session", None)
    if not session:
        return
    try:
        if key_id:
            server.json("DELETE", f"/api-keys/{key_id}", auth=session)
        server.json("POST", "/auth/logout", auth=session)
        print("\nDeleted the temporary API key and signed out.")
    except (ImmichError, OSError) as error:
        print(f"\nCouldn't clean up ({error}). In Immich, delete the API key that starts with \"ImmichDeck proof\".")


def pick_albums(server: Immich) -> list[dict]:
    albums = sorted(server.json("GET", "/albums"), key=lambda a: a["albumName"].lower())
    if not albums:
        raise Stop("There are no albums in Immich. Create one there first, then run this again.")
    print("\nAlbums:")
    for n, album in enumerate(albums, 1):
        print(f"  {n}. {album['albumName']} ({album['assetCount']} items)")
    chosen = re.findall(r"\d+", ask("Add both items to which albums? (numbers, such as 1 or 1,3) "))
    picked = [albums[int(n) - 1] for n in dict.fromkeys(chosen) if 0 < int(n) <= len(albums)]
    if not picked:
        raise Stop("No album was chosen, so nothing was imported.")
    return picked


def import_items(server: Immich, owner: str, items, albums) -> tuple[set[str], dict[str, str]]:
    """One run of the importer. Returns (filenames uploaded, {filename: asset ID})."""
    existing, uploads, ids = server.find("steam_", owner), set(), {}
    for item, path in items:
        if match := existing.get(item.filename):
            state = "in Immich's trash" if match["isTrashed"] else "already in Immich"
            print(f"   {item.filename}: {state}, not uploaded")
            ids[item.filename] = match["id"]
            continue
        taken = item.taken.isoformat(timespec="seconds")
        result = server.upload(path, item.filename, taken, sidecar(item), sha1(path))
        ids[item.filename] = result["id"]
        if result["status"] != "created":
            print(f"   {item.filename}: Immich already has this exact file, not uploaded")
            continue
        uploads.add(item.filename)
        print(f"   {item.filename}: uploaded")
        added = server.json("PUT", "/albums/assets", {"albumIds": [a["id"] for a in albums], "assetIds": [result["id"]]})
        if not added["success"]:
            print(f"   Couldn't add it to the album: {added.get('error')}")
    return uploads, ids


def check(server: Immich, item: steam.Item, asset_id: str, albums, uploaded: bool) -> bool:
    """Waits for Immich to process an item, then compares it with what Steam says."""
    tag = f"Steam/{item.game.replace('/', '-')}"
    for _ in range(60):
        asset = server.json("GET", f"/assets/{asset_id}")
        exif = asset.get("exifInfo") or {}
        # Tags are written last.
        if exif.get("dateTimeOriginal") and asset.get("tags"):
            break
        time.sleep(1)
    date = exif.get("dateTimeOriginal")
    date = date and datetime.fromisoformat(date)
    local = datetime.fromisoformat(asset["localDateTime"]).replace(tzinfo=None)
    tags = [t["value"] for t in asset.get("tags", [])]
    inside = {a["id"] for a in server.json("GET", f"/albums?assetId={asset_id}")}
    results = [
        ("Date", date == item.taken.replace(microsecond=0), date and show_time(date.astimezone(item.taken.tzinfo))),
        ("Shown as", local == item.taken.replace(tzinfo=None, microsecond=0), local),
        ("Time zone", zone_offset(exif.get("timeZone")) == item.taken.utcoffset(), exif.get("timeZone")),
        ("Tag", tags == [tag], ", ".join(tags)),
        ("Description", exif.get("description") == item.game, exif.get("description")),
    ]
    in_albums = {a["id"] for a in albums} <= inside
    if uploaded or in_albums:
        results.append(("Albums", in_albums, f"in {len(inside)}"))
    else:
        print(f"\n   {item.filename} was already in Immich, so its albums were left alone")
    print(f"\n   {item.filename}{' (in trash)' if asset['isTrashed'] else ''}")
    for name, passed, value in results:
        print(f"     {'PASS' if passed else 'FAIL'}  {name}: {value}")
    return all(passed for _, passed, _ in results)


def zone_offset(name: str | None) -> timedelta | None:
    """Reads Immich's "UTC-5" or "UTC+5:30" style."""
    if not (m := re.fullmatch(r"UTC(?:([+-])(\d+)(?::(\d+))?)?", name or "")):
        return None
    size = timedelta(hours=int(m[2] or 0), minutes=int(m[3] or 0))
    return -size if m[1] == "-" else size


def run_import(library: steam.Library, shots, clips, options):
    shot = choose(shots, options.screenshot, "screenshot")
    clip = choose(clips, options.clip, "clip")
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise Stop("ffmpeg wasn't found, so the clip can't be repackaged.")
    # /tmp is kept in memory on many systems, which is too small for clips.
    with tempfile.TemporaryDirectory(prefix="immichdeck-", dir=options.temp) as temp:
        for item in (shot, clip):
            item.game = library.game_name(item.game_id)
        items = [(shot, shot.path), (clip, prepare_clip(clip, Path(temp)))]

        print("\nReady to import into Immich (only these two, this is a test):")
        for item, path in items:
            print(f"  {item.kind}: {item.game}, {show_time(item.taken)}, {path.stat().st_size / 1e6:.1f} MB")
        try:
            server = Immich(ask("\nImmich address, such as https://photos.example.com: "))
        except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
            raise Stop(f"Couldn't reach Immich there: {getattr(error, 'reason', error)}") from None
        version = server.version
        print(f"Immich {version['major']}.{version['minor']}.{version['patch']}, "
              f"{'HTTPS' if server.encrypted else 'plain HTTP'}")
        if version["major"] != 3:
            print("Warning: this has only been written for Immich 3.")

        key_id = None
        try:
            owner, key_id = sign_in(server)
            albums = pick_albums(server)
            print("\nFirst run")
            first, ids = import_items(server, owner, items, albums)
            print("\n5. What Immich shows")
            passed = [check(server, item, ids[item.filename], albums, item.filename in first) for item, _ in items]
            print("\nSecond run")
            second, _ = import_items(server, owner, items, albums)
            print(f"\nResult: {len(first)} uploaded in the first run and {len(second)} in the second, "
                  f"checks {'passed' if all(passed) else 'FAILED'}")
            return all(passed) and not second
        finally:
            sign_out(server, key_id)


def choose(items: list[steam.Item], wanted: str | None, kind: str) -> steam.Item:
    if wanted:
        items = [i for i in items if i.path.name == Path(wanted).name]
    if not items:
        raise Stop(f"No {kind} was found{' with that name' if wanted else ' for this Steam account'}.")
    return items[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["inspect", "import"])
    parser.add_argument("--screenshot", metavar="NAME", help="filename to import (default: the newest)")
    parser.add_argument("--clip", metavar="NAME", help="clip folder to import (default: the newest)")
    parser.add_argument("--account", help="Steam account ID, one of the numbered folders in userdata (default: signed in last)")
    parser.add_argument("--temp", default="/var/tmp", help="where to build the MP4 (default: %(default)s)")
    options = parser.parse_args()

    if not (root := steam.find_steam(Path.home())):
        raise Stop("Steam wasn't found in this user's home folder.")
    known = steam.accounts(root)
    if options.account:
        account, reason = Path(options.account).name, "chosen with --account"
    else:
        account, reason = steam.current_account(root)
    if account not in known:
        problem = "That isn't a Steam account" if options.account else "Couldn't tell which Steam account is signed in"
        raise Stop(f"{problem}. Pass --account with one of these numbers: {', '.join(known) or 'none found'}")
    library = steam.Library(root, account)
    shots, clips = inspect(library, reason)
    if options.action == "inspect":
        return 0
    if not sys.stdin.isatty():
        raise Stop("Run this in a terminal, because it asks for your password.")
    return 0 if run_import(library, shots, clips, options) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Stop, ImmichError) as error:
        sys.exit(f"\nStopped: {error}")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
