import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { UserError, api } from "../api";
import { signInWithPasskey, supported } from "../passkeys";
import { Logo, applyBranding, useMe, useSession } from "../session";
import type { Branding } from "../types";
import { Labelled, Load, formValues, message } from "../ui";

const SSO_ERRORS: Record<string, string> = {
  sso: "Single sign-on did not work. Try again or contact your administrator.",
  sso_off: "Single sign-on is not set up.",
  sso_unavailable: "Your organization's sign-in service does not answer. Try again in a few minutes.",
  sso_mfa: "Your organization requires a second factor. Sign in again and confirm it.",
  sso_link: "Your account here is not connected to single sign-on yet. Ask an administrator to allow it.",
  sso_no_account: "You have no account here. Ask an administrator to add you.",
  sso_disabled: "Your account is disabled. Contact your administrator.",
};

export function SignIn() {
  const { me, ready, signIn } = useSession();
  const at = useLocation();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [second, setSecond] = useState<string | null>(null);
  const options = useQuery({
    queryKey: ["auth-options"],
    queryFn: () => api.get<{ local: boolean; sso: boolean; passkeys: boolean; branding: Branding }>("/auth/options"),
  });
  useEffect(() => { if (options.data) { applyBranding(options.data.branding); document.title = "Sign in"; } }, [options.data]);
  const wanted = (at.state as { from?: string } | null)?.from ?? "/";
  const from = /^\/(?![/\\])/.test(wanted) ? wanted : "/";
  if (me && ready) return <Navigate to={from} replace />;
  const code = new URLSearchParams(at.search).get("error");
  const shown = error ?? (code ? (SSO_ERRORS[code] ?? SSO_ERRORS.sso!) : null);
  return (
    <main className="center">
      <div className="panel">
        <Load from={options} rows={3}>
          {(o) => (
            <>
              <Logo brand={o.branding} />
              <h1>{second ? "Enter your code" : "Sign in"}</h1>
              {shown && <p className="notice bad" role="alert">{shown}</p>}
              {second && (
                <form onSubmit={async (e) => {
                  const v = formValues(e);
                  setBusy(true);
                  setError(null);
                  try {
                    await signIn((await api.post<{ access_token: string }>("/auth/mfa", { token: second, code: v.code ?? "" })).access_token);
                  } catch (x) { setError(message(x)); } finally { setBusy(false); }
                }}>
                  <Labelled label="Code" hint="Six digits from your authenticator app, or one of your recovery codes."><input name="code" autoComplete="one-time-code" autoCapitalize="off" spellCheck={false} required minLength={6} maxLength={40} autoFocus /></Labelled>
                  <button className="btn primary" disabled={busy}>{busy ? "Checking…" : "Continue"}</button>
                  <button type="button" className="btn quiet" onClick={() => { setSecond(null); setError(null); }}>Start again</button>
                </form>
              )}
              {!second && o.sso && <a className="btn primary" href={`/api/v1/auth/sso/start?then=${encodeURIComponent(from)}`}>Continue with single sign-on</a>}
              {!second && o.local && (
                <form onSubmit={async (e) => {
                  const v = formValues(e);
                  setBusy(true);
                  setError(null);
                  try {
                    const got = await api.post<{ access_token: string | null; mfa_token: string | null }>("/auth/login", { email: v.email ?? "", password: v.password ?? "" });
                    if (got.mfa_token) setSecond(got.mfa_token);
                    else await signIn(got.access_token!);
                  } catch (x) { setError(message(x)); } finally { setBusy(false); }
                }}>
                  <Labelled label="Email"><input name="email" type="email" autoComplete="username" required /></Labelled>
                  <Labelled label="Password"><input name="password" type="password" autoComplete="current-password" required /></Labelled>
                  <button className={`btn ${o.sso ? "" : "primary"}`} disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
                </form>
              )}
              {!second && o.passkeys && supported() && (
                <div className="stack"><button type="button" className="btn" disabled={busy} onClick={async () => {
                  setBusy(true);
                  setError(null);
                  try { await signIn(await signInWithPasskey()); } catch (x) { setError(message(x)); } finally { setBusy(false); }
                }}>Sign in with a passkey</button></div>
              )}
            </>
          )}
        </Load>
      </div>
    </main>
  );
}

/** With a token from an email, no current password is asked. */
export function PasswordForm({ onDone, label, token }: { onDone: () => void; label: string; token?: string }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form onSubmit={async (e) => {
      const form = e.currentTarget, data = new FormData(form);
      e.preventDefault();
      if (data.get("new") !== data.get("again")) return setError("The new passwords do not match.");
      setBusy(true);
      setError(null);
      try {
        await (token ? api.post("/auth/password", { token, new: data.get("new") }) : api.post("/me/password", { current: data.get("current"), new: data.get("new") }));
        form.reset();
        onDone();
      } catch (x) { setError(message(x)); } finally { setBusy(false); }
    }}>
      {error && <p className="notice bad" role="alert">{error}</p>}
      {!token && <Labelled label="Current password"><input name="current" type="password" autoComplete="current-password" required /></Labelled>}
      <Labelled label="New password" hint="At least 14 characters. A short sentence works well."><input name="new" type="password" autoComplete="new-password" minLength={14} required /></Labelled>
      <Labelled label="Repeat the new password"><input name="again" type="password" autoComplete="new-password" minLength={14} required /></Labelled>
      <button className="btn primary" disabled={busy}>{label}</button>
    </form>
  );
}

/** Opened from an emailed link. The token is in the fragment, so no server log contains it. */
export function ChoosePassword() {
  const { signOut, me } = useSession();
  const token = useRef(useLocation().hash.slice(1)).current;
  const [done, setDone] = useState(false);
  const options = useQuery({ queryKey: ["auth-options"], queryFn: () => api.get<{ branding: Branding }>("/auth/options") });
  useEffect(() => { document.title = "Choose a password"; if (options.data) applyBranding(options.data.branding); }, [options.data]);
  return (
    <main className="center">
      <div className="panel">
        <Logo brand={options.data?.branding ?? {}} />
        <h1>{done ? "Password saved" : "Choose a password"}</h1>
        {!token ? <p className="notice bad" role="alert">{message(new UserError("This link is incomplete. Copy the whole address from your email."))}</p>
          : done ? <div className="stack"><p role="status">You can now sign in with it.</p><Link className="btn primary" to="/login" onClick={() => { if (me) void signOut(); }}>Go to sign-in</Link></div>
          : <PasswordForm token={token} label="Save password" onDone={() => setDone(true)} />}
      </div>
    </main>
  );
}

export function ChangePassword() {
  const { reload, signOut } = useSession();
  const me = useMe();
  useEffect(() => { document.title = "Choose your own password"; }, []);
  return (
    <main className="center">
      <div className="panel">
        <Logo brand={me.organization.branding} name={me.organization.name} />
        <h1>Choose your own password</h1>
        <p className="muted">You signed in with a temporary password.</p>
        <PasswordForm label="Save and continue" onDone={() => void reload()} />
        <div className="stack"><button className="btn quiet" onClick={() => void signOut()}>Sign out</button></div>
      </div>
    </main>
  );
}
