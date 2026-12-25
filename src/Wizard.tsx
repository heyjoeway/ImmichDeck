import { DialogButton, Focusable, Navigation, TextField } from "@decky/ui";
import { toaster } from "@decky/api";
import { ReactNode, useEffect, useState } from "react";
import { AlbumPicker } from "./Albums";
import { Mode, Server, State, checkServer, finishSetup, loadState, messageOf, pasteKey, setAuto, signIn, useBackendState } from "./backend";
import { Card } from "./Card";
import { ItemGrid, MISSING, pickedItems, useItems } from "./ItemGrid";
import { Button, Content, Note, Page, Problem } from "./Page";
import { SecretField } from "./SecretField";
import { MODES, importLabel, shortAddress } from "./text";

const STEPS = ["Immich server", "Sign in", "Albums", "Auto-import", "What's already in Steam"];

/** What someone has filled in so far. Never the password or a pasted key. */
interface Draft { step: number; address: string; server?: Server; email: string; withKey: boolean; albums: string[]; auto: Mode; items: string[] }
/** Kept by Steam account, so that leaving setup halfway loses nothing. */
const drafts = new Map<string, Draft>();

export function SetupPage() {
  const state = useBackendState();
  // The key starts the wizard again if someone else signs in to Steam.
  return state ? <Wizard key={state.account} state={state} /> : <Page title="ImmichDeck"><Content><Note>Waiting for Steam…</Note></Content></Page>;
}

function Wizard({ state }: { state: State }) {
  // Someone who is already set up is only here to sign in again.
  const [again, setAgain] = useState(state.ready);
  const [draft, setDraft] = useState<Draft>(() => {
    const saved = state.ready ? undefined : drafts.get(state.account);
    const start = saved ?? {
      step: state.signedIn && !state.ready ? 2 : 0, address: shortAddress(state.server), email: "", withKey: false,
      albums: state.albums.map((a) => a.id), auto: state.auto, items: [],
    };
    return state.signedIn ? start : { ...start, step: Math.min(start.step, start.server ? 1 : 0) };
  });
  const [password, setPassword] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const { step, server } = draft;
  const change = (patch: Partial<Draft>) => setDraft((old) => ({ ...old, ...patch }));
  useEffect(() => { if (!again) drafts.set(state.account, draft); }, [draft, again]);
  const go = (next: number) => { setError(""); change({ step: next }); };
  const back = () => go(step - 1);
  const attempt = async (action: () => Promise<void>) => {
    if (busy) return;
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

  const connect = () => draft.address.trim() && attempt(async () => {
    const found = await checkServer(draft.address);
    change({ server: found, withKey: draft.withKey || !found.passwordLogin });
    go(1);
  });
  const enter = () => attempt(async () => {
    if (draft.withKey) await pasteKey(server!.server, apiKey);
    else await signIn(server!.server, draft.email.trim(), password);
    setPassword("");
    setApiKey("");
    if ((await loadState())?.ready) return close("Signed in");
    setAgain(false);
    go(2);
  });
  const finish = (keys: string[]) => attempt(async () => {
    await finishSetup(keys);
    drafts.delete(state.account);
    close("ImmichDeck is ready");
  });

  const backButton = <Button onClick={back}>Back</Button>;
  const signedIn = !again && state.signedIn && state.problem?.kind !== "key" && (!server || server.server === state.server);
  const problem = <Problem>{error}</Problem>;
  return (
    <Page title={again ? STEPS[step] : `Step ${step + 1} of ${STEPS.length}: ${STEPS[step]}`}
      onBack={step ? back : () => Navigation.NavigateBack()} backLabel={step ? "Previous step" : "Leave setup"}>
      {step === 0 && (
        <Content key="server" footer={<Button onClick={connect}>{busy ? "Connecting…" : "Continue"}</Button>}>
          {state.name && <Note>For the Steam account {state.name}</Note>}
          <TextField label="Address" description="Such as photos.example.com or 192.168.1.10:2283"
            value={draft.address} onChange={(e) => change({ address: e.target.value })} />
          {problem}
        </Content>
      )}
      {step === 1 && <SignInStep key="sign-in" {...{ draft, change, signedIn, password, setPassword, apiKey, setApiKey, busy, problem }}
        address={shortAddress(state.server)} back={backButton} onEnter={enter} onNext={() => go(2)} onServer={() => go(0)} />}
      {step === 2 && <AlbumPicker key="albums" picked={draft.albums} onPick={(albums) => change({ albums })} button="Continue"
        back={backButton} onDone={() => go(3)} />}
      {step === 3 && (
        <Content key="auto" footer={<>{backButton}<Button onClick={() => attempt(async () => { await setAuto(draft.auto); go(4); })}>Continue</Button></>}>
          <Note>Choose when to automatically import photos from Steam to Immich.</Note>
          <Focusable style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {MODES.map(({ data, label, description }) => (
              <Card key={data} title={label} picked={draft.auto === data} onPick={() => change({ auto: data })}>{description}</Card>
            ))}
          </Focusable>
          {problem}
        </Content>
      )}
      {step === 4 && <ExistingStep key="existing" state={state} picked={draft.items} onPick={(items) => change({ items })}
        back={backButton} problem={problem} onDone={finish} />}
    </Page>
  );
}

function SignInStep({ draft, change, signedIn, address, password, setPassword, apiKey, setApiKey, busy, problem, back, onEnter, onNext, onServer }: {
  draft: Draft; change: (patch: Partial<Draft>) => void; signedIn: boolean; address: string;
  password: string; setPassword: (text: string) => void; apiKey: string; setApiKey: (text: string) => void;
  busy: boolean; problem: ReactNode; back: ReactNode; onEnter: () => void; onNext: () => void; onServer: () => void;
}) {
  const { server, withKey, email } = draft;
  const [another, setAnother] = useState(false);
  if (!server || (signedIn && !another)) {
    return (
      <Content key="done" footer={<>{back}<Button onClick={onNext}>Continue</Button></>}>
        <Note>You're signed in to {address}.</Note>
        <DialogButton onClick={() => server ? setAnother(true) : onServer()}>Sign in again</DialogButton>
      </Content>
    );
  }
  const word = withKey ? "API key" : "password";
  const filled = withKey ? apiKey.trim() : email.trim() && password;
  return (
    <Content key="form" footer={<>{back}<Button disabled={!filled} onClick={onEnter}>
      {busy ? "Signing in…" : server.encrypted ? "Sign in" : "Sign in anyway"}</Button></>}>
      <Note>{shortAddress(server.server)} runs Immich {server.version}.{!server.tested && " ImmichDeck hasn't been tested with this version."}</Note>
      {!server.encrypted && <Problem>This address isn't encrypted. Your {word} can be read by others on the network between this device and the server.</Problem>}
      {withKey ? (
        <>
          <Note>
            {!server.passwordLogin && "This server has password sign-in turned off. "}
            In Immich, create an API key in your account settings with these permissions: {server.permissions.join(", ")}.
          </Note>
          <SecretField key="key" label="API key" value={apiKey} onChange={setApiKey} />
        </>
      ) : (
        <>
          <Note>Your password is used once to create an API key that can't delete anything. It isn't saved.</Note>
          <TextField key="email" label="Immich email" value={email} onChange={(e) => change({ email: e.target.value })} />
          <SecretField key="password" label="Immich password" value={password} onChange={setPassword} />
        </>
      )}
      {problem}
      {server.passwordLogin && (
        <DialogButton onClick={() => change({ withKey: !withKey })}>{withKey ? "Use a password instead" : "Use an API key instead"}</DialogButton>
      )}
    </Content>
  );
}

function ExistingStep({ state, picked, onPick, back, problem, onDone }: {
  state: State; picked: string[]; onPick: (keys: string[]) => void; back: ReactNode; problem: ReactNode; onDone: (keys: string[]) => void;
}) {
  const items = useItems(state);
  // Finishing too early would also decide about items that aren't shown yet.
  const checked = state.checked && !state.settling && !!items;
  const [ready, setReady] = useState(checked);
  useEffect(() => { if (checked) setReady(true); }, [checked]);
  if (!ready || !items) {
    return (
      <Content key="checking" footer={back}>
        {state.problem ? <Problem>{state.problem.message}</Problem> : <Note>Checking Steam and Immich…</Note>}
      </Content>
    );
  }
  const chosen = pickedItems(items, picked);
  const ignore = () => onDone([]);
  const start = () => { if (chosen.length) onDone(chosen.map((i) => i.key)); };
  return (
    <Content key="grid" onSecondaryButton={start} onSecondaryActionDescription={`Import (${chosen.length})`}
      onMenuButton={ignore} onMenuActionDescription="Ignore"
      footer={<><Button onClick={ignore}>Ignore</Button><Button disabled={!chosen.length} onClick={start}>{importLabel(chosen)}</Button></>}>
      <Note>Choose which existing screenshots and clips to import.</Note>
      {problem}
      <ItemGrid state={state} items={items} picked={picked} onPick={onPick} button={back} filter={MISSING} />
    </Content>
  );
}
