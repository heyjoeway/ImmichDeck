import { DialogButton, Dropdown, Focusable } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useMemo, useRef, useState } from "react";
import { FaCheckCircle, FaExclamationTriangle, FaFilm, FaImage } from "react-icons/fa";
import { Item, State, Status, getItems, getThumbnail, importItems, useBackendState } from "./backend";
import { Note, Page } from "./Page";
import { showError } from "./Panel";
import { STATUS, plural } from "./text";

const PAGE_SIZE = 60;
const ALL = "all";
const SORTS = [{ data: "newest", label: "Newest first" }, { data: "oldest", label: "Oldest first" }, { data: "game", label: "By game" }];
const showDate = (taken: string) => new Date(taken).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

export function SelectorPage() {
  const state = useBackendState();
  return state?.signedIn && state.ready ? <Selector key={state.account} state={state} />
    : <Page title="Choose items"><Note>Set up ImmichDeck in the Quick Access panel first.</Note></Page>;
}

/** Calls back once, when an element is on screen or close to it. */
function useSeen(onSeen: () => void, deps: unknown[]) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      observer.disconnect();
      onSeen();
    }, { rootMargin: "400px" });
    if (ref.current) observer.observe(ref.current);
    return () => observer.disconnect();
  }, deps);
  return ref;
}

function Selector({ state }: { state: State }) {
  const [items, setItems] = useState<Item[]>();
  const [kind, setKind] = useState(ALL);
  const [game, setGame] = useState(ALL);
  const [status, setStatus] = useState(ALL);
  const [sort, setSort] = useState("newest");
  const [picked, setPicked] = useState(new Set<string>());
  const [focused, setFocused] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);

  // Any of these changing means that some item's status did.
  useEffect(() => { getItems().then(setItems).catch(showError); }, [JSON.stringify(state.counts), state.queued, state.activity?.key]);

  const games = useMemo(() => [...new Set(items?.map((i) => i.game))].sort((a, b) => a.localeCompare(b)), [items]);
  const shown = useMemo(() => {
    const list = (items ?? []).filter((i) => (kind === ALL || i.kind === kind) && (game === ALL || i.game === game)
      && (status === ALL || i.status === status));
    // The backend sends the newest first, and sorting keeps that order within a game.
    if (sort === "oldest") list.reverse();
    return sort === "game" ? list.sort((a, b) => a.game.localeCompare(b.game)) : list;
  }, [items, kind, game, status, sort]);
  useEffect(() => setLimit(PAGE_SIZE), [kind, game, status, sort]);
  const end = useSeen(() => setLimit(limit + PAGE_SIZE), [limit, shown]);

  // Something can be moved to the trash, or disappear from Steam, after it was picked.
  const chosen = items?.filter((i) => picked.has(i.key) && i.status !== "trashed").map((i) => i.key) ?? [];
  const selectable = shown.filter((i) => i.status !== "trashed");
  const allPicked = selectable.length > 0 && selectable.every((i) => picked.has(i.key));

  const toggle = (item: Item) => {
    if (item.status === "trashed") return void toaster.toast({ title: "It's in Immich's trash", body: "Restore it in Immich." });
    const next = new Set(picked);
    next.delete(item.key) || next.add(item.key);
    setPicked(next);
  };
  const toggleAll = () => setPicked(allPicked ? new Set() : new Set([...picked, ...selectable.map((i) => i.key)]));
  const start = () => {
    if (!chosen.length) return;
    importItems(chosen).then((count) => {
      toaster.toast({ title: "ImmichDeck", body: `Importing ${plural(count, "item")}` });
      setPicked(new Set());
    }).catch(showError);
  };

  const filter = (all: string, options: { data: string; label: string }[], value: string, change: (value: string) => void) => (
    <div style={{ flex: "1 1 0", minWidth: 0 }}>
      <Dropdown rgOptions={all ? [{ data: ALL, label: all }, ...options] : options} selectedOption={value} onChange={({ data }) => change(data)} />
    </div>
  );
  const detail = shown.find((i) => i.key === focused);

  return (
    <Page title="Choose items">
      <Focusable onSecondaryButton={start} onSecondaryActionDescription={`Import (${chosen.length})`}
        onOptionsButton={toggleAll} onOptionsActionDescription={allPicked ? "Select none" : "Select all"}>
        <Focusable flow-children="row" style={{ display: "flex", gap: 8, marginBottom: 8 }}>
          {filter("Screenshots and clips", [{ data: "screenshot", label: "Screenshots" }, { data: "clip", label: "Clips" }], kind, setKind)}
          {filter("All games", games.map((g) => ({ data: g, label: g })), game, setGame)}
          {filter("Any status", (Object.keys(STATUS) as Status[]).map((s) => ({ data: s, label: STATUS[s].label })), status, setStatus)}
          {filter("", SORTS, sort, setSort)}
        </Focusable>
        <Focusable flow-children="row" style={{ display: "flex", gap: 8, marginBottom: 12 }}>
          <DialogButton disabled={!chosen.length} onClick={start}>Import {plural(chosen.length, "item")}</DialogButton>
          <DialogButton disabled={!selectable.length} onClick={toggleAll}>{allPicked ? "Select none" : `Select all ${selectable.length} shown`}</DialogButton>
        </Focusable>
        {items && !shown.length && <Note>{items.length ? "Nothing matches these filters." : "Steam has no screenshots or saved clips for this account."}</Note>}
        <Focusable flow-children="grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: 12 }}>
          {shown.slice(0, limit).map((item) => (
            <Cell key={item.key} item={item} picked={picked.has(item.key)} importing={state.activity?.key === item.key}
              onToggle={() => toggle(item)} onFocus={() => setFocused(item.key)} />
          ))}
        </Focusable>
        <div ref={end} />
      </Focusable>
      {(detail?.error || detail?.warning) && (
        <div style={{ position: "sticky", bottom: -24, margin: "12px -8px 0", padding: 8, background: "#23262e", borderRadius: 4 }}>
          <FaExclamationTriangle /> {detail.error || detail.warning}
        </div>
      )}
    </Page>
  );
}

function Cell({ item, picked, importing, onToggle, onFocus }: {
  item: Item; picked: boolean; importing: boolean; onToggle: () => void; onFocus: () => void;
}) {
  const [picture, setPicture] = useState("");
  const seen = useSeen(() => { getThumbnail(item.key).then(setPicture).catch(() => {}); }, [item.key]);
  const { label, color } = STATUS[item.status];
  const Icon = item.kind === "clip" ? FaFilm : FaImage;
  return (
    <Focusable onActivate={onToggle} onOKActionDescription={picked ? "Deselect" : "Select"} onGamepadFocus={onFocus}
      style={{ background: "#23262e", borderRadius: 4, overflow: "hidden", opacity: item.status === "trashed" ? 0.5 : 1,
        outline: picked ? "3px solid #1a9fff" : "none" }}>
      <div ref={seen} style={{ position: "relative", aspectRatio: "16 / 10", background: "#0e141b", display: "flex", alignItems: "center", justifyContent: "center" }}>
        {picture ? <img src={picture} onError={() => setPicture("")} style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : <Icon size={28} opacity={0.4} />}
        <Icon style={{ position: "absolute", left: 6, bottom: 6, filter: "drop-shadow(0 0 2px #000)" }} />
        {picked && <FaCheckCircle size={22} color="#1a9fff" style={{ position: "absolute", right: 6, top: 6, background: "#fff", borderRadius: "50%" }} />}
      </div>
      <div style={{ padding: "6px 8px", fontSize: 12, lineHeight: 1.4 }}>
        <div style={{ fontSize: 14, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{item.game}</div>
        <div style={{ opacity: 0.7 }}>{showDate(item.taken)}</div>
        <div style={{ color }}>{importing ? "Importing…" : item.queued ? "Waiting" : label} {(item.warning || item.error) && <FaExclamationTriangle />}</div>
      </div>
    </Focusable>
  );
}
