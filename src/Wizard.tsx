import { ButtonItem, DialogButton, Navigation, TextField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useState } from "react";
import { AlbumPicker } from "./Albums";
import { Server, State, checkServer, finishSetup, loadState, messageOf, pasteKey, setAuto, signIn, useBackendState } from "./backend";
import { Note, Page, Problem } from "./Page";
import { MODES, plural, shortAddress } from "./text";

const STEPS = ["Immich server", "Sign in", "Albums", "Auto-import", "What's already in Steam"];

export function SetupPage() {
  const state = useBackendState();
  // The key starts the wizard again if someone else signs in to Steam.
  return state ? <Wizard key={state.account} state={state} /> : <Page title="ImmichDeck"><Note>Waiting for Steam…</Note></Page>;
}

function Wizard({ state }: { state: State }) {
  // Someone who left halfway carries on after signing in. Someone already set up is here to sign in again.
  const [step, setStep] = useState(state.signedIn && !state.ready ? 2 : 0);
  const [again] = useState(state.ready);
  const [server, setServer] = useState<Server>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const go = (next: number) => { setError(""); setStep(next); };
  const back = step === 0 || (step === 2 && !server) ? undefined : () => go(step - 1);
  const attempt = async (action: () => Promise<void>) => {
    setError("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const close = (body: string) => {
    toaster.toast({ title: "ImmichDeck", body });
    Navigation.NavigateBack();
  };
  const signedIn = async () => {
    const next = await loadState();
    next?.ready ? close("Signed in") : go(2);
  };

  return (
    <Page key={step} title={again && step < 2 ? STEPS[step] : `Step ${step + 1} of ${STEPS.length}: ${STEPS[step]}`} onCancel={back}>
      {state.name && <Note>For the Steam account {state.name}</Note>}
      {step === 0 && <ServerStep address={shortAddress(state.server)} busy={busy}
        onNext={(address) => attempt(async () => { setServer(await checkServer(address)); go(1); })} />}
      {step === 1 && server && <SignInStep server={server} busy={busy}
        onPassword={(email, password) => attempt(async () => { await signIn(server.server, email, password); await signedIn(); })}
        onKey={(key) => attempt(async () => { await pasteKey(server.server, key); await signedIn(); })} />}
      {step === 2 && <AlbumPicker chosen={state.albums} button="Continue" onDone={() => go(3)} />}
      {step === 3 && MODES.map(({ data, label, description }) => (
        <ButtonItem key={data} label={label} description={description} disabled={busy}
          onClick={() => attempt(async () => { await setAuto(data); go(4); })}>Choose</ButtonItem>
      ))}
      {step === 4 && <ExistingStep state={state} busy={busy}
        onAnswer={(yes) => attempt(async () => { await finishSetup(yes); close("ImmichDeck is ready"); })} />}
      <Problem>{error}</Problem>
    </Page>
  );
}

function ServerStep({ address, busy, onNext }: { address: string; busy: boolean; onNext: (address: string) => void }) {
  const [text, setText] = useState(address);
  return (
    <>
      <TextField label="Address" description="Such as photos.example.com or 192.168.1.10:2283"
        value={text} onChange={(e) => setText(e.target.value)} />
      <DialogButton disabled={busy || !text.trim()} onClick={() => onNext(text)}>{busy ? "Connecting…" : "Continue"}</DialogButton>
    </>
  );
}

function SignInStep({ server, busy, onPassword, onKey }: {
  server: Server; busy: boolean; onPassword: (email: string, password: string) => void; onKey: (key: string) => void;
}) {
  const [withKey, setWithKey] = useState(!server.passwordLogin);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [key, setKey] = useState("");
  const word = withKey ? "API key" : "password";
  return (
    <>
      <Note>{shortAddress(server.server)} runs Immich {server.version}.{!server.tested && " ImmichDeck hasn't been tested with this version."}</Note>
      {!server.encrypted && <Problem>This address isn't encrypted. Your {word} can be read by others on the network between this device and the server.</Problem>}
      {withKey ? (
        <>
          <Note>
            {!server.passwordLogin && "This server has password sign-in turned off. "}
            In Immich, create an API key in your account settings with these permissions: {server.permissions.join(", ")}.
          </Note>
          <TextField key="key" label="API key" bIsPassword value={key} onChange={(e) => setKey(e.target.value)} />
        </>
      ) : (
        <>
          <Note>Your password is used once to create an API key that can't delete anything. It isn't saved.</Note>
          <TextField key="email" label="Immich email" value={email} onChange={(e) => setEmail(e.target.value)} />
          <TextField key="password" label="Immich password" bIsPassword value={password} onChange={(e) => setPassword(e.target.value)} />
        </>
      )}
      <DialogButton disabled={busy || !(withKey ? key.trim() : email.trim() && password)}
        onClick={() => withKey ? onKey(key) : onPassword(email.trim(), password)}>
        {busy ? "Signing in…" : server.encrypted ? "Sign in" : "Sign in anyway"}
      </DialogButton>
      {server.passwordLogin && (
        <DialogButton style={{ marginTop: 8 }} disabled={busy} onClick={() => setWithKey(!withKey)}>
          {withKey ? "Use a password instead" : "Use an API key instead"}
        </DialogButton>
      )}
    </>
  );
}

function ExistingStep({ state, busy, onAnswer }: { state: State; busy: boolean; onAnswer: (yes: boolean) => void }) {
  const { counts } = state;
  // Without this, a quick answer would also decide about items that aren't in the counts yet.
  if (!state.checked || state.settling) return state.problem ? <Problem>{state.problem.message}</Problem> : <Note>Checking Steam and Immich…</Note>;
  const total = Object.values(counts).reduce((a, b) => a + b, 0), there = counts.imported + counts.trashed;
  return (
    <>
      <Note>Steam has {plural(total, "screenshot or clip").replace("screenshot or clips", "screenshots and clips")}. {there} of them {there === 1 ? "is" : "are"} already in Immich.</Note>
      {counts.new > 0 ? (
        <>
          <DialogButton disabled={busy} onClick={() => onAnswer(true)}>Import the other {counts.new}</DialogButton>
          <DialogButton style={{ marginTop: 8 }} disabled={busy} onClick={() => onAnswer(false)}>Skip them</DialogButton>
          <Note><br />If you skip them, you can still import them later with Import missing or Choose items.</Note>
        </>
      ) : <DialogButton disabled={busy} onClick={() => onAnswer(false)}>Finish</DialogButton>}
    </>
  );
}
