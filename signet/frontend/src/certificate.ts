/**
 * Sign with a personal certificate from a .p12 or .pfx file. The file is opened in this browser.
 * The private key and its password are never sent anywhere, and nothing is stored.
 */
import * as asn1 from "asn1js";
import * as pkijs from "pkijs";

const RSA = "1.2.840.113549.1.1.1", EC = "1.2.840.10045.2.1";
const CURVES: Record<string, string> = { "1.2.840.10045.3.1.7": "P-256", "1.3.132.0.34": "P-384", "1.3.132.0.35": "P-521" };
const KEY = "1.2.840.113549.1.12.10.1.1", SHROUDED = "1.2.840.113549.1.12.10.1.2", CERT = "1.2.840.113549.1.12.10.1.3";

export interface Identity { name: string; issuer: string; until: Date; certificate: string; chain: string[]; sign: (data: Uint8Array) => Promise<string> }
export class CertificateProblem extends Error {}

export const toBase64 = (data: ArrayBuffer | Uint8Array): string => {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  let out = "";
  for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(out);
};
export const fromBase64 = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

function nameOf(rdn: pkijs.RelativeDistinguishedNames): string {
  const find = (oid: string) => rdn.typesAndValues.find((t) => String(t.type) === oid)?.value.valueBlock.value;
  return String(find("2.5.4.3") ?? find("2.5.4.10") ?? "Unknown");
}

/** WebCrypto returns r and s side by side. Certificates use the DER form. */
export function ecdsaToDer(raw: Uint8Array): Uint8Array {
  const half = raw.length / 2;
  const int = (part: Uint8Array) => {
    let i = 0;
    while (i < part.length - 1 && part[i] === 0) i++;
    const body = part.subarray(i);
    const value = body[0]! & 0x80 ? Uint8Array.of(0, ...body) : body;
    return Uint8Array.of(2, value.length, ...value);
  };
  const body = Uint8Array.of(...int(raw.subarray(0, half)), ...int(raw.subarray(half)));
  return body.length < 128 ? Uint8Array.of(0x30, body.length, ...body) : Uint8Array.of(0x30, 0x81, body.length, ...body);
}

export async function openIdentity(file: ArrayBuffer, password: string): Promise<Identity> {
  const secret = new TextEncoder().encode(password).buffer as ArrayBuffer;
  const certs: pkijs.Certificate[] = [];
  let key: pkijs.PrivateKeyInfo | null = null;
  try {
    const pfx = pkijs.PFX.fromBER(file);
    await pfx.parseInternalValues({ password: secret, checkIntegrity: true });
    const safe = pfx.parsedValue!.authenticatedSafe!;
    await safe.parseInternalValues({ safeContents: safe.safeContents.map(() => ({ password: secret })) });
    for (const part of safe.parsedValue.safeContents as { value: pkijs.SafeContents }[])
      for (const bag of part.value.safeBags) {
        const id = String(bag.bagId);
        if (id === CERT) {
          const parsed = (bag.bagValue as pkijs.CertBag).parsedValue;
          if (parsed instanceof pkijs.Certificate) certs.push(parsed);
        } else if (id === KEY) key = bag.bagValue as pkijs.PrivateKeyInfo;
        else if (id === SHROUDED) {
          const bagValue = bag.bagValue as pkijs.PKCS8ShroudedKeyBag & { parseInternalValues(p: { password: ArrayBuffer }): Promise<void> };
          if (!bagValue.parsedValue) await bagValue.parseInternalValues({ password: secret });
          key = bagValue.parsedValue ?? null;
        }
      }
  } catch (e) {
    console.warn("The certificate file could not be opened", (e as Error).name);
    throw new CertificateProblem("This file could not be opened. Check the password. Files that use old encryption (RC2 or 3DES) have to be exported again with AES.");
  }
  if (!key || !certs.length) throw new CertificateProblem("This file has no private key with a certificate.");
  const algorithm = key.privateKeyAlgorithm;
  const kind = String(algorithm.algorithmId);
  const curve = kind === EC ? CURVES[(algorithm.algorithmParams as asn1.ObjectIdentifier).valueBlock.toString()] : undefined;
  if (kind !== RSA && !curve) throw new CertificateProblem("This type of key is not supported. Use an RSA or an EC P-256, P-384 or P-521 key.");
  const spec = kind === RSA ? { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" } : { name: "ECDSA", namedCurve: curve! };
  const signKey = await crypto.subtle.importKey("pkcs8", key.toSchema().toBER(false), spec, false, ["sign"]);

  // Find the certificate of this key by checking a signature, not by trusting the order in the file.
  const how = kind === RSA ? { name: "RSASSA-PKCS1-v1_5" } : { name: "ECDSA", hash: "SHA-256" };
  const probe = crypto.getRandomValues(new Uint8Array(32));
  const proof = await crypto.subtle.sign(how, signKey, probe);
  let mine: pkijs.Certificate | null = null;
  for (const c of certs) {
    try {
      const pub = await crypto.subtle.importKey("spki", c.subjectPublicKeyInfo.toSchema().toBER(false), spec, false, ["verify"]);
      if (await crypto.subtle.verify(how, pub, proof, probe)) { mine = c; break; }
    } catch { /* a certificate with another kind of key */ }
  }
  if (!mine) throw new CertificateProblem("The certificate in this file does not belong to its private key.");
  const der = (c: pkijs.Certificate) => toBase64(c.toSchema(true).toBER(false));
  return {
    name: nameOf(mine.subject), issuer: nameOf(mine.issuer), until: mine.notAfter.value,
    certificate: der(mine), chain: certs.filter((c) => c !== mine).map(der),
    sign: async (data) => {
      const out = new Uint8Array(await crypto.subtle.sign(how, signKey, data as BufferSource));
      return toBase64(kind === RSA ? out : ecdsaToDer(out));
    },
  };
}
