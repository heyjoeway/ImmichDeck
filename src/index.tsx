import { addEventListener, definePlugin, removeEventListener, routerHook, toaster } from "@decky/api";
import { staticClasses } from "@decky/ui";
import { FaCloudUploadAlt } from "react-icons/fa";
import { AlbumsPage } from "./Albums";
import { Panel, ROUTES } from "./Panel";
import { SelectorPage } from "./Selector";
import { reportSteam } from "./steam";
import { SetupPage } from "./Wizard";

export default definePlugin(() => {
  routerHook.addRoute(ROUTES.setup, SetupPage, { exact: true });
  routerHook.addRoute(ROUTES.select, SelectorPage, { exact: true });
  routerHook.addRoute(ROUTES.albums, AlbumsPage, { exact: true });
  const listener = addEventListener<[{ message: string }]>("notice",
    ({ message }) => { toaster.toast({ title: "Immich imports are on hold", body: message }); });
  const stopReporting = reportSteam();
  return {
    name: "ImmichDeck",
    titleView: <div className={staticClasses.Title}>ImmichDeck</div>,
    content: <Panel />,
    icon: <FaCloudUploadAlt />,
    onDismount: () => {
      stopReporting();
      removeEventListener("notice", listener);
      Object.values(ROUTES).forEach((route) => routerHook.removeRoute(route));
    },
  };
});
