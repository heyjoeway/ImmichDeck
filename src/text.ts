import { Kind, Mode, Status } from "./backend";

export const STATUS: Record<Status, { label: string; color: string }> = {
  new: { label: "New", color: "#1a9fff" },
  failed: { label: "Failed", color: "#ff6d5a" },
  skipped: { label: "Skipped", color: "#8b929a" },
  imported: { label: "Imported", color: "#59bf40" },
  removed: { label: "Removed", color: "#c9a227" },
  trashed: { label: "In trash", color: "#c9a227" },
};

export const MODES: { data: Mode; label: string; description: string }[] = [
  { data: "on", label: "On", description: "Imports new items as soon as Steam saves them" },
  { data: "idle", label: "Only when no game is running", description: "New items wait until you stop playing" },
  { data: "off", label: "Off", description: "Imports only what you choose" },
];

export const kindName = (kind: Kind) => kind === "clip" ? "clip" : "screenshot";
export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
/** Server addresses are stored with /api on the end, which nobody types. */
export const shortAddress = (server: string | null) => (server ?? "").replace(/\/api$/, "");
