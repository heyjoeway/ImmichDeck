import { ButtonItem, ConfirmModal, DropdownItem, Field, Navigation, PanelSection, PanelSectionRow, ProgressBarWithInfo, showModal } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { version } from "../package.json";
import { State, importMissing, importNew, messageOf, refresh, setAuto, signOut, useBackendState } from "./backend";
import { MODES, STATUS, kindName, plural, shortAddress } from "./text";
import { Update, findUpdate, installUpdate } from "./update";

export const ROUTES = { setup: "/immichdeck/setup", select: "/immichdeck/select", albums: "/immichdeck/albums" };

const open = (route: string) => {
  Navigation.Navigate(route);
  Navigation.CloseSideMenus();
};
export const showError = (e: unknown) => { toaster.toast({ title: "ImmichDeck", body: messageOf(e) }); };

const STEP = { check: "Checking", prepare: "Preparing", upload: "Uploading", album: "Adding to albums" };

function StatusLine({ state }: { state: State }) {
  const { activity, problem, queued, last, counts } = state;
  if (activity) {
    const part = activity.step === "upload" && activity.total ? activity.sent / activity.total * 100 : 0;
    return (
      <>
        <Field label={activity.game} bottomSeparator="none" />
        <ProgressBarWithInfo layout="below" description={queued > 1 ? `${queued - 1} more waiting` : undefined}
          sOperationText={`${STEP[activity.step]} ${kindName(activity.kind)}`} indeterminate={activity.step !== "upload"} nProgress={part} />
      </>
    );
  }
  if (problem) return <Field label="Imports are on hold" description={problem.message} />;
  if (!state.checked) return <Field label="Checking Immich…" />;
  if (queued) return <Field label={`${plural(queued, "item")} waiting`} />;
  if (last) return <Field label={`Last ${kindName(last.kind)}: ${STATUS[last.status].label.toLowerCase()}`} description={last.error || last.game} />;
  return <Field label={counts.new ? `${plural(counts.new, "new item")}` : "Nothing new to import"} />;
}

/** The installed version, and a button when there's a newer one. */
function VersionLine() {
  const [update, setUpdate] = useState<Update>();
  useEffect(() => { findUpdate().then(setUpdate).catch((e) => console.warn("[ImmichDeck] Update check failed:", messageOf(e))); }, []);
  return update ? (
    <PanelSectionRow>
      <ButtonItem layout="below" description={`Version ${version} is installed`}
        onClick={() => installUpdate(update).catch(showError)}>Update to {update.version}</ButtonItem>
    </PanelSectionRow>
  ) : <PanelSectionRow><Field label="Version" description={version} /></PanelSectionRow>;
}

export function Panel() {
  return <><MainPanel /><PanelSection><VersionLine /></PanelSection></>;
}

function MainPanel() {
  const state = useBackendState();
  const ready = !!state?.signedIn && state.ready;
  // Opening the panel looks for changes in Immich, and tries again if imports are on hold.
  useEffect(() => { if (ready) refresh().catch(() => {}); }, [state?.account, ready]);

  if (!state) return <PanelSection><PanelSectionRow><Field label="Waiting for Steam…" /></PanelSectionRow></PanelSection>;
  if (!ready) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label="Not set up yet" description={`Import ${state.name || "this account"}'s screenshots and clips into Immich`} />
        </PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" onClick={() => open(ROUTES.setup)}>Set up</ButtonItem></PanelSectionRow>
      </PanelSection>
    );
  }

  const { counts } = state, fresh = counts.new + counts.failed, missing = fresh + counts.skipped + counts.removed;
  const confirmSignOut = () => showModal(
    <ConfirmModal strTitle="Sign out of Immich?" strOKButtonText="Sign out" onOK={() => { signOut().catch(showError); }}
      strDescription="Imports stop, and the API key is deleted from this device. It can't delete itself from Immich, so delete it in your Immich account settings too. Unless you pasted your own key, its name starts with ImmichDeck." />);

  return (
    <>
      <PanelSection>
        <PanelSectionRow><StatusLine state={state} /></PanelSectionRow>
        {state.problem?.kind === "key" && (
          <PanelSectionRow><ButtonItem layout="below" onClick={() => open(ROUTES.setup)}>Sign in again</ButtonItem></PanelSectionRow>
        )}
        {state.warnings.map((text) => <PanelSectionRow key={text}><Field label="Warning" description={text} /></PanelSectionRow>)}
        <PanelSectionRow>
          <DropdownItem label="Auto-import" layout="below" rgOptions={MODES.map(({ data, label }) => ({ data, label }))}
            selectedOption={state.auto} onChange={({ data }) => { setAuto(data).catch(showError); }} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={!fresh} description="New or failed"
            onClick={() => importNew().catch(showError)}>Import new ({fresh})</ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={!missing} description="Also ignored, or removed from Immich"
            onClick={() => importMissing().catch(showError)}>Import missing ({missing})</ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" onClick={() => open(ROUTES.select)}>Choose items</ButtonItem></PanelSectionRow>
      </PanelSection>
      <PanelSection title="Settings">
        <PanelSectionRow><Field label="Steam account" description={state.name || state.account} /></PanelSectionRow>
        <PanelSectionRow><Field label="Immich server" description={shortAddress(state.server)} /></PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" description={state.albums.map((a) => a.name).join(", ") || "None"}
            onClick={() => open(ROUTES.albums)}>Albums</ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" onClick={() => open(ROUTES.setup)}>Change server or sign-in</ButtonItem></PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" onClick={confirmSignOut}>Sign out</ButtonItem></PanelSectionRow>
      </PanelSection>
    </>
  );
}
