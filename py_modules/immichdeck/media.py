"""Prepares items for Immich: repackages clips as MP4 and writes the sidecar."""
import hashlib
import os
import re
import shutil
import subprocess
from datetime import timezone
from pathlib import Path
from xml.sax.saxutils import escape

from . import steam


class MediaError(Exception):
    """This one item can't be imported. The message is shown to the user."""


class Stopped(Exception):
    """The plugin is shutting down."""


def sha1(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha1").hexdigest()


def tag(item: steam.Item) -> str:
    # Immich splits tags at every slash, so one in a game's name would make an extra level.
    return f"Steam/{item.game.replace('/', '-')}"


def sidecar(item: steam.Item) -> str:
    """The XMP file that gives Immich the date, tag and description."""
    def clean(text):
        return escape(re.sub(r"[\x00-\x1f]", "", text))
    # The description is written twice because one inside a picture would beat dc:description.
    name = clean(item.game)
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
   <digiKam:TagsList><rdf:Seq><rdf:li>{clean(tag(item))}</rdf:li></rdf:Seq></digiKam:TagsList>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def ffmpeg(arguments: list, check=lambda: None) -> bytes:
    # Decky points this at its own bundled libraries, which the system's ffmpeg can't use.
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    if original := env.get("LD_LIBRARY_PATH_ORIG"):
        env["LD_LIBRARY_PATH"] = original
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *map(str, arguments)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as process:
        try:
            while True:
                try:
                    output, errors = process.communicate(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    check()
        except BaseException:
            process.kill()
            raise
    if process.returncode:
        raise MediaError(f"ffmpeg couldn't read the clip: {errors.decode(errors='replace').strip()[-300:]}")
    return output


def thumbnail(item: steam.Item) -> bytes:
    """A small JPEG for the selector, or nothing. Uses Steam's own where there is one."""
    ready = item.path / "thumbnail.jpg" if item.kind == "clip" else item.path.parent / "thumbnails" / item.path.name
    try:
        if ready.suffix.lower() in (".jpg", ".jpeg") and ready.is_file():
            return ready.read_bytes()
        source = item.path
        if item.kind == "clip":
            # The start of the picture stream is enough to get its first frame.
            source = "concat:" + "|".join(map(str, steam.stream_files(steam.sessions(item.path)[0])[0][:2]))
        return ffmpeg(["-i", source, "-frames:v", "1", "-vf", "scale=320:-2", "-f", "mjpeg", "-"])
    except (OSError, ValueError, IndexError, MediaError):
        return b""


def make_mp4(item: steam.Item, folder: Path, check=lambda: None) -> Path:
    """Repackages a clip as one MP4 without re-encoding. Writes only inside `folder`."""
    if not shutil.which("ffmpeg"):
        raise MediaError("ffmpeg isn't installed, so clips can't be imported.")
    needed = 2 * sum(p.stat().st_size for p in item.path.glob("video/*/*.m4s"))
    if (free := shutil.disk_usage(folder).free) < needed:
        raise MediaError(f"This clip needs {needed / 1e9:.1f} GB of free space, but only {free / 1e9:.1f} GB is left.")
    try:
        sessions = [steam.stream_files(session) for session in steam.sessions(item.path)]
    except ValueError as error:
        raise MediaError(f"The clip is damaged: {error}.") from None

    # bitexact leaves ffmpeg's version out of the file.
    output = ["-c", "copy", "-fflags", "+bitexact", "-metadata",
              f"creation_time={item.taken.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "-movflags", "+faststart"]
    parts = []
    for n, streams in enumerate(sessions):
        joined = [folder / f"{n}-{i}.m4s" for i in range(len(streams))]
        for files, stream in zip(streams, joined):
            steam.join_stream(files, stream, check)
        inputs = [a for stream in joined for a in ("-i", stream)]
        maps = [a for i in range(len(joined)) for a in ("-map", i)]
        parts.append(folder / f"part{n}.mp4")
        # Clips are cut from longer recordings, so their streams start at different non-zero
        # times. copyts keeps that difference, which keeps sound and picture in step.
        ffmpeg(["-copyts", *inputs, *maps, "-avoid_negative_ts", "make_zero", *output, parts[-1]], check)
        for stream in joined:
            stream.unlink()
    if len(parts) == 1:
        return parts[0]
    playlist, whole = folder / "parts.txt", folder / "whole.mp4"
    playlist.write_text("".join(f"file '{p.name}'\n" for p in parts))
    ffmpeg(["-f", "concat", "-i", playlist, "-map", "0", *output, whole], check)
    return whole
