# ImmichDeck

A Decky plugin that imports Steam screenshots and saved clips into
[Immich](https://immich.app), with the date they have in Steam and no duplicates.

It's being built and tested on a Bazzite desktop, and it targets Immich 3. SteamOS and handhelds
may work, but are untested.

## Installation

1. In Decky's settings, turn on Developer Mode under General.
2. Under Developer, enter this address in Install Plugin from URL and select Install:

   ```
   https://github.com/heyjoeway/ImmichDeck/releases/latest/download/immichdeck.zip
   ```

3. Open ImmichDeck in the Quick Access menu and choose Set up.

When there's a new version, an update button appears in the plugin's panel. Your setup is kept.

Your password is used once to create an Immich API key that can't delete anything. It isn't
saved or logged. Clips need ffmpeg, but screenshots don't.

## Building

Needs Node.js, pnpm and zip. Run `./build-zip.sh`, which creates `out/immichdeck.zip`.

## Releasing

Every push to the default branch that changes the plugin runs the tests and publishes a release
with the next patch version. For a bigger jump, set `version` in `package.json` to the version you
want. Changes to only the docs, tests or workflow don't publish anything.

## The code

| File | What it does |
| --- | --- |
| `src/` | The interface: `Wizard.tsx` is setup, `Panel.tsx` the Quick Access panel, and `ItemGrid.tsx` the grid that setup and `Selector.tsx` share |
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
