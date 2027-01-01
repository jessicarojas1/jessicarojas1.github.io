/** Second factor for people who sign in with a password. */
import { useEffect, useState } from "react";
import { api } from "../api";
import { Logo, useMe, useSession } from "../session";
import { Actions, Labelled, Modal, Status, formValues, message, useAction } from "../ui";

interface Secret { key: string; uri: string; qr: string }
const spaced = (key: string) => key.replace(/(.{4})/g, "$1 ").trim();

/** Password, then the picture and a first code, then the recovery codes. */
export function Setup({ onDone }: { onDone: () => void }) {
  const [secret, setSecret] = useState<Secret | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const attempt = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await fn(); } catch (x) { setError(message(x)); } finally { setBusy(false); }
  };
  if (codes) return <Recovery codes={codes} onDone={onDone} />;
  return (
    <>
      {error && <p className="notice bad" role="alert">{error}</p>}
      {!secret ? (
        <form key="password" onSubmit={(e) => { const v = formValues(e); void attempt(async () => setSecret(await api.post<Secret>("/me/mfa/setup", { password: v.password ?? "" }))); }}>
          <p>You need an authenticator app on your phone, for example Microsoft Authenticator, Google Authenticator or 1Password.</p>
          <Labelled label="Your password"><input name="password" type="password" autoComplete="current-password" required /></Labelled>
          <Actions><button className="btn primary" disabled={busy}>Continue</button></Actions>
        </form>
      ) : (
        <form key="code" onSubmit={(e) => { const v = formValues(e); void attempt(async () => setCodes((await api.post<{ recovery_codes: string[] }>("/me/mfa/enable", { code: v.code ?? "" })).recovery_codes)); }}>
          <p>Scan this with the app. Then type the six digits that it shows.</p>
          <img className="qr" src={secret.qr} alt="QR code for your authenticator app. The key below is the same as text." />
          <details><summary>Cannot scan it?</summary><p className="hint">Type this key into the app: <code className="wrap">{spaced(secret.key)}</code></p></details>
          <Labelled label="Code from the app"><input name="code" inputMode="numeric" autoComplete="one-time-code" required minLength={6} maxLength={7} autoFocus /></Labelled>
          <Actions><button className="btn primary" disabled={busy}>Turn on</button></Actions>
        </form>
      )}
    </>
  );
}

function Recovery({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="stack">
      <p role="status">Keep these recovery codes somewhere safe. Each one replaces your phone once. They are not shown again.</p>
      <ul className="codes" aria-label="Recovery codes">{codes.map((c) => <li key={c}><code>{c}</code></li>)}</ul>
      <Actions>
        <button className="btn" onClick={() => void navigator.clipboard.writeText(codes.join("\n")).then(() => setCopied(true), () => setCopied(false))}>{copied ? "Copied" : "Copy"}</button>
        <button className="btn primary" onClick={onDone}>I have saved them</button>
      </Actions>
    </div>
  );
}

/** Card in the profile. */
export function TwoStep() {
  const me = useMe();
  const { reload } = useSession();
  const [busy, run] = useAction();
  const [open, setOpen] = useState<"setup" | "codes" | "off" | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const close = () => { setOpen(null); setCodes(null); void reload(); };
  const left = me.mfa.recovery_codes_left;
  return (
    <div className="card">
      <header><h2>Two-step sign-in</h2><Status value={me.mfa.enabled ? "active" : "draft"} label={me.mfa.enabled ? "On" : "Off"} /></header>
      <p className="muted small">{me.mfa.enabled ? `Signing in needs your password and a code from your app. You have ${left} recovery ${left === 1 ? "code" : "codes"} left.` : "Protects your account if somebody learns your password."}</p>
      <div className="row">
        {!me.mfa.enabled && <button className="btn btn-sm primary" onClick={() => setOpen("setup")}>Set up</button>}
        {me.mfa.enabled && <button className="btn btn-sm" onClick={() => setOpen("codes")}>New recovery codes</button>}
        {me.mfa.enabled && !me.mfa.required && <button className="btn btn-sm" onClick={() => setOpen("off")}>Turn off</button>}
      </div>
      {open === "setup" && <Modal title="Set up two-step sign-in" small onClose={close}><Setup onDone={close} /></Modal>}
      {(open === "codes" || open === "off") && (
        <Modal title={open === "off" ? "Turn off two-step sign-in" : "New recovery codes"} small onClose={close}>
          {codes ? <Recovery codes={codes} onDone={close} /> : (
            <form onSubmit={(e) => { const v = formValues(e); const body = { password: v.password ?? "", code: v.code ?? "" }; void run(async () => {
              if (open === "off") { await api.post("/me/mfa/disable", body); close(); }
              else setCodes((await api.post<{ recovery_codes: string[] }>("/me/mfa/recovery-codes", body)).recovery_codes);
            }, open === "off" ? "Two-step sign-in is off." : undefined); }}>
              <p>{open === "off" ? "Your password alone will be enough to sign in. Your passkeys are removed." : "Your old recovery codes stop working."}</p>
              <Labelled label="Your password"><input name="password" type="password" autoComplete="current-password" required /></Labelled>
              <Labelled label="Code" hint="From your app, or a recovery code."><input name="code" autoComplete="one-time-code" required minLength={6} maxLength={40} /></Labelled>
              <Actions><button className={`btn ${open === "off" ? "danger" : "primary"}`} disabled={busy}>{open === "off" ? "Turn off" : "Create codes"}</button></Actions>
            </form>
          )}
        </Modal>
      )}
    </div>
  );
}

/** Shown instead of the app when the organization requires two-step sign-in. */
export function RequiredSetup() {
  const { reload, signOut } = useSession();
  const me = useMe();
  useEffect(() => { document.title = "Set up two-step sign-in"; }, []);
  return (
    <main className="center">
      <div className="panel">
        <Logo brand={me.organization.branding} name={me.organization.name} />
        <h1>Set up two-step sign-in</h1>
        <p className="muted">{me.organization.name} requires it for everyone who signs in with a password.</p>
        <Setup onDone={() => void reload()} />
        <div className="stack"><button className="btn quiet" onClick={() => void signOut()}>Sign out</button></div>
      </div>
    </main>
  );
}
