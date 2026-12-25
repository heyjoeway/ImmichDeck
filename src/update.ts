import { version as current } from "../package.json";
import { name } from "../plugin.json";

// Decky only looks for updates in its own store, so this checks GitHub instead.
const LATEST = "https://api.github.com/repos/heyjoeway/ImmichDeck/releases/latest";
const ZIP = "immichdeck.zip";
const INSTALL_TYPE_UPDATE = 2;

export interface Update { version: string; url: string; hash: string }

const parse = (version: string) => version.split(".").map(Number);

export function isNewer(version: string, than: string): boolean {
  const [a, b] = [parse(version), parse(than)];
  const i = a.findIndex((n, k) => n !== b[k]);
  return i >= 0 && a[i] > b[i];
}

/** The latest release, or undefined if this version is already up to date. */
export async function findUpdate(): Promise<Update | undefined> {
  const response = await fetch(LATEST);
  if (!response.ok) throw new Error(`GitHub returned ${response.status}`);
  const release = await response.json();
  const version = String(release.tag_name).replace(/^v/, "");
  const zip = release.assets?.find((asset: any) => asset.name === ZIP);
  if (!zip || !isNewer(version, current)) return undefined;
  return { version, url: zip.browser_download_url, hash: String(zip.digest ?? "").replace(/^sha256:/, "") };
}

/** Opens Decky's own install prompt. Decky checks the download against the hash. */
export async function installUpdate({ version, url, hash }: Update) {
  const backend = (window as any).DeckyBackend;
  if (!backend?.call) throw new Error("Decky's installer wasn't found. Install from the URL instead.");
  await backend.call("utilities/install_plugin", url, name, version, hash, INSTALL_TYPE_UPDATE);
}
