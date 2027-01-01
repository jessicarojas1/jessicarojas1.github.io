/** Passkeys: converts between the server's text and the bytes that browsers use. */
import { api, UserError } from "./api";

interface Asked<T> { token: string; options: T }
interface Descriptor { id: string; type: "public-key"; transports?: AuthenticatorTransport[] }
interface CreateJson { challenge: string; user: { id: string; name: string; displayName: string }; excludeCredentials?: Descriptor[] }
interface GetJson { challenge: string; allowCredentials?: Descriptor[] }

export const supported = () => typeof window.PublicKeyCredential === "function";

export function toBytes(text: string): Uint8Array<ArrayBuffer> {
  const plain = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(plain, (c) => c.charCodeAt(0));
}
export function toText(data: ArrayBuffer): string {
  return btoa(Array.from(new Uint8Array(data), (b) => String.fromCharCode(b)).join("")).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
const ids = (list?: Descriptor[]) => (list ?? []).map((d) => ({ ...d, id: toBytes(d.id) }));

/** Browsers report "cancelled" and "timed out" in the same way, on purpose. */
async function prompt(work: () => Promise<Credential | null>): Promise<PublicKeyCredential> {
  try {
    const got = await work();
    if (got) return got as PublicKeyCredential;
  } catch (e) {
    const name = (e as Error).name;
    if (name === "InvalidStateError") throw new UserError("This device already has a passkey for your account.");
    if (name !== "NotAllowedError" && name !== "AbortError") throw new UserError("This browser or device could not use a passkey here.");
  }
  throw new UserError("No passkey was used. Try again when you are ready.");
}

export async function signInWithPasskey(): Promise<string> {
  const { token, options } = await api.post<Asked<GetJson>>("/auth/passkey/options", {});
  const got = await prompt(() => navigator.credentials.get({ publicKey: { ...options, challenge: toBytes(options.challenge), allowCredentials: ids(options.allowCredentials) } }));
  const r = got.response as AuthenticatorAssertionResponse;
  const credential = { id: got.id, rawId: toText(got.rawId), type: got.type, response: {
    authenticatorData: toText(r.authenticatorData), clientDataJSON: toText(r.clientDataJSON), signature: toText(r.signature), userHandle: r.userHandle ? toText(r.userHandle) : null } };
  return (await api.post<{ access_token: string }>("/auth/passkey", { token, credential })).access_token;
}

export async function addPasskey(password: string, name: string): Promise<void> {
  const { token, options } = await api.post<Asked<CreateJson>>("/me/passkeys/options", { password });
  const publicKey = { ...options, challenge: toBytes(options.challenge), user: { ...options.user, id: toBytes(options.user.id) }, excludeCredentials: ids(options.excludeCredentials) };
  const got = await prompt(() => navigator.credentials.create({ publicKey: publicKey as unknown as PublicKeyCredentialCreationOptions }));
  const r = got.response as AuthenticatorAttestationResponse;
  const credential = { id: got.id, rawId: toText(got.rawId), type: got.type, response: { attestationObject: toText(r.attestationObject), clientDataJSON: toText(r.clientDataJSON) } };
  await api.post("/me/passkeys", { token, name, credential });
}
