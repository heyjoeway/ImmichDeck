# ImmichDeck

A Decky plugin that will import Steam screenshots and saved clips into
[Immich](https://immich.app), with the date they have in Steam and no duplicates.

There is no plugin yet. This is milestone 1, a script that tests the design by importing one
screenshot and one clip.

## Running the proof

Run it on the device that has the Steam library. It needs Python 3.11 or newer and ffmpeg, an
Immich 3 server, and at least one album in Immich.

```bash
python3 proof/proof.py inspect
```

This only reads Steam's files and prints what it finds.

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
