import { Focusable, Navigation } from "@decky/ui";
import { ReactNode, useEffect, useState } from "react";
import { Album, getAlbums, messageOf, setAlbums, useBackendState } from "./backend";
import { Card } from "./Card";
import { Button, Content, Note, Page, Problem } from "./Page";
import { plural } from "./text";

/** Lets someone pick any number of albums, then saves them. `picked` has album IDs. */
export function AlbumPicker({ picked, onPick, button, back, onDone }: {
  picked: string[]; onPick: (ids: string[]) => void; button: string; back?: ReactNode; onDone: () => void;
}) {
  const [albums, setList] = useState<Album[]>();
  const [error, setError] = useState("");
  const load = () => {
    setError("");
    getAlbums().then(setList).catch((e) => setError(messageOf(e)));
  };
  useEffect(load, []);

  const chosen = albums?.filter((a) => picked.includes(a.id)) ?? [];
  const toggle = (id: string) => onPick(picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id]);
  const save = () => {
    if (!albums) return error ? load() : undefined;
    setAlbums(chosen.map(({ id, name }) => ({ id, name }))).then(onDone).catch((e) => setError(messageOf(e)));
  };
  const label = albums ? button : error ? "Try again" : "Loading…";

  return (
    <Content onSecondaryButton={save} onSecondaryActionDescription={label}
      info={albums && `${plural(chosen.length, "album")} selected`}
      footer={<>{back}<Button onClick={save}>{label}</Button></>}>
      <Note>New imports are added to every album you select. Select none if you don't want to use albums.</Note>
      <Problem>{error}</Problem>
      {albums?.length === 0 && <Note>There are no albums in Immich yet. You can create one there and choose it later.</Note>}
      <Focusable flow-children="grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: 12 }}>
        {albums?.map((album) => (
          <Card key={album.id} title={album.name} picked={picked.includes(album.id)} onPick={() => toggle(album.id)}>
            {plural(album.count ?? 0, "item")}
          </Card>
        ))}
      </Focusable>
    </Content>
  );
}

export function AlbumsPage() {
  const state = useBackendState();
  return <Page title="Albums">{state?.signedIn && <SavedAlbums key={state.account} chosen={state.albums} />}</Page>;
}

function SavedAlbums({ chosen }: { chosen: Album[] }) {
  const [picked, setPicked] = useState(chosen.map((a) => a.id));
  return <AlbumPicker picked={picked} onPick={setPicked} button="Save" onDone={() => Navigation.NavigateBack()} />;
}
