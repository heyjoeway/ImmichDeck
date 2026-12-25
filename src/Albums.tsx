import { DialogButton, Navigation, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { Album, getAlbums, messageOf, setAlbums, useBackendState } from "./backend";
import { Note, Page, Problem } from "./Page";
import { plural } from "./text";

/** Lets someone pick any number of albums, then saves them. */
export function AlbumPicker({ chosen, button, onDone }: { chosen: Album[]; button: string; onDone: () => void }) {
  const [albums, setList] = useState<Album[]>();
  const [picked, setPicked] = useState(new Set(chosen.map((a) => a.id)));
  const [error, setError] = useState("");
  const load = () => {
    setError("");
    getAlbums().then(setList).catch((e) => setError(messageOf(e)));
  };
  useEffect(load, []);

  const toggle = (id: string, on: boolean) => setPicked((old) => {
    const next = new Set(old);
    on ? next.add(id) : next.delete(id);
    return next;
  });
  const save = () => setAlbums(albums!.filter((a) => picked.has(a.id)).map(({ id, name }) => ({ id, name })))
    .then(onDone).catch((e) => setError(messageOf(e)));

  return (
    <>
      <Note>New imports are added to every album you turn on. Leave them all off to use none.</Note>
      <Problem>{error}</Problem>
      {albums?.map((album) => (
        <ToggleField key={album.id} label={album.name} description={plural(album.count ?? 0, "item")}
          checked={picked.has(album.id)} onChange={(on) => toggle(album.id, on)} />
      ))}
      {albums?.length === 0 && <Note>There are no albums in Immich yet. You can create one there and choose it later.</Note>}
      {!albums && !error && <Note>Loading albums…</Note>}
      {albums ? <DialogButton onClick={save}>{button}</DialogButton>
        : error && <DialogButton onClick={load}>Try again</DialogButton>}
    </>
  );
}

export function AlbumsPage() {
  const state = useBackendState();
  return (
    <Page title="Albums">
      {state?.signedIn && <AlbumPicker key={state.account} chosen={state.albums} button="Save" onDone={() => Navigation.NavigateBack()} />}
    </Page>
  );
}
