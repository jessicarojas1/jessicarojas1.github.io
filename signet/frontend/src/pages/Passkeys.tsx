/** Card in the profile: the person's own passkeys. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { dateTime } from "../format";
import { addPasskey, supported } from "../passkeys";
import { useMe } from "../session";
import { Actions, Empty, Labelled, Load, Modal, formValues, useAction, useFeedback } from "../ui";

interface Passkey { id: string; name: string; synced: boolean; created_at: string; last_used_at: string | null }

export function Passkeys() {
  const me = useMe();
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [busy, run] = useAction();
  const [adding, setAdding] = useState(false);
  const mine = useQuery({ queryKey: ["my-passkeys"], queryFn: () => api.get<Passkey[]>("/me/passkeys") });
  const changed = () => client.invalidateQueries({ queryKey: ["my-passkeys"] });
  const ready = me.mfa.enabled && supported();
  const remove = async (p: Passkey) => {
    const sure = await ask({ title: `Remove “${p.name}”?`, text: "You can no longer sign in with it. Also delete it on the device, or the device keeps offering it.", action: "Remove", danger: true });
    if (sure !== null) void run(async () => { await api.del(`/me/passkeys/${p.id}`); await changed(); }, "Passkey removed.");
  };
  return (
    <div className="card">
      <header><h2>Passkeys</h2>{ready && <button className="btn btn-sm" onClick={() => setAdding(true)}>Add passkey</button>}</header>
      <p className="muted small">Sign in with your fingerprint, face or device PIN. Unlike a password or code, a passkey does not work on a false website.</p>
      {!me.mfa.enabled && <p className="small">Set up two-step sign-in first. It is your way back in when you lose the device.</p>}
      {me.mfa.enabled && !supported() && <p className="small">This browser does not support passkeys.</p>}
      <Load from={mine}>{(l) => l.length === 0 ? (ready ? <Empty title="No passkeys yet" /> : null) : (
        <ul className="list">{l.map((p) => (
          <li key={p.id}>
            <span className="grow"><strong>{p.name}</strong><span className="muted small">{[p.synced ? "Kept in a password manager" : "On one device", p.last_used_at ? `last used ${dateTime(p.last_used_at)}` : `added ${dateTime(p.created_at)}`].join(" · ")}</span></span>
            <button className="btn btn-sm" disabled={busy} aria-label={`Remove ${p.name}`} onClick={() => void remove(p)}>Remove</button>
          </li>))}</ul>)}</Load>
      {adding && (
        <Modal title="Add a passkey" small onClose={() => setAdding(false)}>
          <form onSubmit={(e) => { const v = formValues(e); void run(async () => { await addPasskey(v.password ?? "", v.name ?? ""); setAdding(false); await changed(); }, "Passkey added."); }}>
            <p>Your browser asks where to keep it: on this device, in your password manager, or on a security key.</p>
            <Labelled label="Name" hint="For example the device it is on."><input name="name" required maxLength={80} autoComplete="off" /></Labelled>
            <Labelled label="Your password"><input name="password" type="password" autoComplete="current-password" required /></Labelled>
            <Actions><button className="btn primary" disabled={busy}>Continue</button></Actions>
          </form>
        </Modal>
      )}
    </div>
  );
}
