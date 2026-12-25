import { toaster } from "@decky/api";
import { useState } from "react";
import { State, importItems, useBackendState } from "./backend";
import { ItemGrid, pickedItems, useItems } from "./ItemGrid";
import { Button, Content, Note, Page } from "./Page";
import { showError } from "./Panel";
import { importLabel, plural } from "./text";

export function SelectorPage() {
  const state = useBackendState();
  return (
    <Page title="Choose items">
      {state?.signedIn && state.ready ? <Selector key={state.account} state={state} />
        : <Content><Note>Set up ImmichDeck in the Quick Access panel first.</Note></Content>}
    </Page>
  );
}

function Selector({ state }: { state: State }) {
  const items = useItems(state);
  const [picked, setPicked] = useState<string[]>([]);
  const chosen = pickedItems(items ?? [], picked);
  const start = () => {
    if (!chosen.length) return;
    importItems(chosen.map((i) => i.key)).then((count) => {
      toaster.toast({ title: "ImmichDeck", body: `Importing ${plural(count, "item")}` });
      setPicked([]);
    }).catch(showError);
  };
  return (
    <Content key={items ? "grid" : "loading"} onSecondaryButton={start} onSecondaryActionDescription={`Import (${chosen.length})`}>
      {items ? <ItemGrid state={state} items={items} picked={picked} onPick={setPicked}
        button={<Button disabled={!chosen.length} onClick={start}>{importLabel(chosen)}</Button>} />
        : <Note>Loading…</Note>}
    </Content>
  );
}
