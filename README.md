# ImmichDeck

A Decky plugin that imports Steam screenshots and saved clips into
[Immich](https://immich.app), with the date they have in Steam and no duplicates.

There's no release yet, so it has to be built. It's being built and tested on a Bazzite desktop, and
it targets Immich 3. SteamOS and handhelds may work, but are untested.

## Building

This needs Node and pnpm, and makes `out/immichdeck.zip`:

```bash
./build-zip.sh
```

In Decky's settings, turn on Developer mode, then use Install Plugin from ZIP File in the
Developer section. Open ImmichDeck in the Quick Access menu and choose Set up.

Your password is used once to create an Immich API key that can't delete anything. It isn't
saved or logged. Clips need ffmpeg, but screenshots don't.

## The code

| File | What it does |
| --- | --- |
| `src/` | The interface: `Wizard.tsx`, `Panel.tsx`, `Selector.tsx` and `Albums.tsx` |
| `main.py` | What the interface can call |
| `py_modules/immichdeck/engine.py` | The worker: scans, checks Immich and imports, one thing at a time |
| `py_modules/immichdeck/account.py` | One Steam account's setup, history and import rules |
| `py_modules/immichdeck/steam.py`, `appinfo.py` | Read Steam's files |
| `py_modules/immichdeck/media.py` | Turns clips into MP4s and writes the sidecar |
| `py_modules/immichdeck/immich.py` | Talks to Immich |

## Running the tests

They use sample Steam folders and a stand-in Immich server, so they touch nothing of yours.
They need Python 3.11 or newer. Without ffmpeg, the clip tests are skipped.

```bash
python3 -m unittest
```

## Running the proof

Run it on the device that has the Steam library. It needs Python 3.11 or newer and ffmpeg, an
Immich 3 server, and at least one album in Immich.

```bash
python3 proof/proof.py inspect
```

This only reads Steam's files and prints what it finds, including any damaged clips.

```bash
python3 proof/proof.py import
```

This does the same, then asks for your Immich address, email and password and imports the
newest screenshot and the newest clip. It checks the date, time zone, tag, description and
album, then runs again to confirm nothing is uploaded twice. Both items stay in Immich.

- Pick other items with `--screenshot NAME` and `--clip NAME`.
- Steam's files are never changed. The MP4 is built in `/var/tmp` and deleted afterwards.
- Your password isn't shown, logged or saved. It's swapped for a temporary API key, which is
  deleted from Immich at the end.

## Credits

Clip joining and shortcut IDs are adapted from
[DeckClip](https://github.com/lreyes9065/deck-clip). See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
