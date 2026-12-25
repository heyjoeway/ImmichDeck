import { Router } from "@decky/ui";
import { setSteam } from "./backend";

const CHECK_MS = 2000;
const RETRY_MS = 30000;

const steamID = (): string => (window as any).App?.m_CurrentUser?.strSteamID ?? "";
const gameRunning = () => !!Router.MainRunningApp;

/** Tells the backend who is signed in and whether a game is running. Returns a function that stops. */
export function reportSteam() {
  let reported = "", nextTry = 0;
  const check = async () => {
    // Plugins can load before anyone is signed in, so this keeps looking.
    const id = steamID(), running = gameRunning(), current = `${id} ${running}`;
    if (current === reported || Date.now() < nextTry) return;
    reported = current;
    try {
      await setSteam(id, running);
    } catch {
      reported = "";
      nextTry = Date.now() + RETRY_MS;
    }
  };
  check();
  const timer = setInterval(check, CHECK_MS);
  return () => clearInterval(timer);
}
