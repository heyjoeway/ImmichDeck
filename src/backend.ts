import { addEventListener, callable, removeEventListener } from "@decky/api";
import { useEffect, useState } from "react";

export type Mode = "on" | "off" | "idle";
export type Kind = "screenshot" | "clip";
export type Status = "new" | "failed" | "skipped" | "imported" | "removed" | "trashed";

export interface Album { id: string; name: string; count?: number }
export interface Server {
  server: string; version: string; tested: boolean; encrypted: boolean; passwordLogin: boolean; permissions: string[];
}
export interface Item {
  key: string; kind: Kind; game: string; taken: string; status: Status; queued: boolean; warning: string; error: string;
}
export interface State {
  account: string; name: string; signedIn: boolean; ready: boolean; checked: boolean;
  /** Items that were only just found, and might not be complete yet. */
  settling: number;
  server: string | null; albums: Album[]; auto: Mode;
  counts: Record<Status, number>; queued: number; warnings: string[];
  activity: { key: string; game: string; kind: Kind; step: "check" | "prepare" | "upload" | "album"; sent: number; total: number } | null;
  last: { game: string; kind: Kind; status: Status; error: string } | null;
  problem: { kind: "key" | "offline" | "other"; message: string } | null;
}

export const setSteam = callable<[steamID: string, gameRunning: boolean]>("set_steam");
export const checkServer = callable<[address: string], Server>("check_server");
export const signOut = callable("sign_out");
export const getAlbums = callable<[], Album[]>("get_albums");
export const setAlbums = callable<[albums: Album[]]>("set_albums");
export const setAuto = callable<[mode: Mode]>("set_auto");
export const finishSetup = callable<[importExisting: boolean]>("finish_setup");
export const getItems = callable<[], Item[]>("get_items");
export const getThumbnail = callable<[key: string], string>("get_thumbnail");
export const refresh = callable("refresh");
export const importNew = callable<[], number>("import_new");
export const importMissing = callable<[], number>("import_missing");
export const importItems = callable<[keys: string[]], number>("import_items");

/** Decky prints every call's arguments to the console. This only turns into the text when it's sent. */
const secret = (text: string) => ({ toJSON: () => text });
type Secret = ReturnType<typeof secret>;
const sendSignIn = callable<[server: string, email: Secret, password: Secret]>("sign_in");
const sendKey = callable<[server: string, key: Secret]>("use_key");
export const signIn = (server: string, email: string, password: string) => sendSignIn(server, secret(email), secret(password));
export const pasteKey = (server: string, key: string) => sendKey(server, secret(key));

export const messageOf = (e: unknown) => e instanceof Error ? e.message : String(e);

const getState = callable<[], State | { account: null }>("get_state");
export const loadState = async () => {
  const state = await getState();
  return state.account === null ? null : state;
};

/** The backend's state, kept up to date. Null until Steam says who is signed in. */
export function useBackendState() {
  const [state, setState] = useState<State | null>(null);
  useEffect(() => {
    const listener = addEventListener<[State | { account: null }]>("state",
      (next) => setState(next.account === null ? null : next));
    loadState().then(setState).catch(() => {});
    return () => removeEventListener("state", listener);
  }, []);
  return state;
}
