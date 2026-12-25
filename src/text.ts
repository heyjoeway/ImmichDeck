import { Item, Kind, Mode, Status } from "./backend";

export const STATUS: Record<Status, { label: string; color: string }> = {
  new: { label: "New", color: "#1a9fff" },
  failed: { label: "Failed", color: "#ff6d5a" },
  skipped: { label: "Ignored", color: "#8b929a" },
  imported: { label: "Imported", color: "#59bf40" },
  removed: { label: "Removed", color: "#c9a227" },
  trashed: { label: "In trash", color: "#c9a227" },
};

export const MODES: { data: Mode; label: string; description: string }[] = [
  { data: "on", label: "Instantly",
    description: "Import new screenshots and clips as they're captured. Video processing and transfer could slightly impact performance." },
  { data: "idle", label: "When Idle", description: "Import only when there is no game running." },
  { data: "off", label: "Off", description: "Import will only occur when manually run from the plugin menu." },
];

export const kindName = (kind: Kind) => kind === "clip" ? "clip" : "screenshot";
export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
/** Such as "Import 2 clips, 1 screenshot". */
export const importLabel = (items: Item[]) => {
  const clips = items.filter((i) => i.kind === "clip").length, screenshots = items.length - clips;
  return `Import ${[clips && plural(clips, "clip"), screenshots && plural(screenshots, "screenshot")].filter(Boolean).join(", ")}`.trim();
};
/** Server addresses are stored with /api on the end, which nobody types. */
export const shortAddress = (server: string | null) => (server ?? "").replace(/\/api$/, "");
