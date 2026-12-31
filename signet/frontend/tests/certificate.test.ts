// Files made by OpenSSL are opened here, and OpenSSL checks the signatures made here.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, describe, expect, it } from "vitest";
import { ecdsaToDer, fromBase64, openIdentity, toBase64 } from "../src/certificate";

const dir = mkdtempSync(join(tmpdir(), "signet-"));
const at = (name: string) => join(dir, name);
const openssl = (...args: string[]) => execFileSync("openssl", args, { stdio: ["ignore", "pipe", "pipe"] }).toString();
afterAll(() => rmSync(dir, { recursive: true }));
const read = (name: string) => { const b = readFileSync(at(name)); return b.buffer.slice(b.byteOffset, b.byteOffset + b.length) as ArrayBuffer; };

function issue(kind: string, newkey: string[]) {
  openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", at(`${kind}-ca.key`), "-out", at(`${kind}-ca.pem`), "-subj", "/CN=Test Authority", "-days", "2");
  openssl("req", "-newkey", ...newkey, "-nodes", "-keyout", at(`${kind}.key`), "-out", at(`${kind}.csr`), "-subj", "/CN=Test Signer");
  openssl("x509", "-req", "-in", at(`${kind}.csr`), "-CA", at(`${kind}-ca.pem`), "-CAkey", at(`${kind}-ca.key`), "-set_serial", "7", "-days", "2", "-out", at(`${kind}.pem`));
  openssl("pkcs12", "-export", "-inkey", at(`${kind}.key`), "-in", at(`${kind}.pem`), "-certfile", at(`${kind}-ca.pem`), "-out", at(`${kind}.p12`),
    "-passout", "pass:test-only", "-keypbe", "AES-256-CBC", "-certpbe", "AES-256-CBC", "-macalg", "sha256");
}

describe("certificate files", () => {
  it.each([["rsa", ["rsa:2048"]], ["p256", ["ec", "-pkeyopt", "ec_paramgen_curve:P-256"]], ["p384", ["ec", "-pkeyopt", "ec_paramgen_curve:P-384"]]])("signs with %s", async (kind, newkey) => {
    issue(kind, newkey);
    const who = await openIdentity(read(`${kind}.p12`), "test-only");
    expect(who.name).toBe("Test Signer");
    expect(who.issuer).toBe("Test Authority");
    expect(who.chain).toHaveLength(1);
    const data = new TextEncoder().encode("signed attributes");
    writeFileSync(at("data"), data);
    writeFileSync(at("sig"), fromBase64(await who.sign(data)));
    writeFileSync(at("cert.der"), fromBase64(who.certificate));
    writeFileSync(at("pub.pem"), openssl("x509", "-inform", "DER", "-in", at("cert.der"), "-pubkey", "-noout"));
    expect(openssl("dgst", "-sha256", "-verify", at("pub.pem"), "-signature", at("sig"), at("data"))).toContain("Verified OK");
  });
  it("refuses a wrong password", async () => { await expect(openIdentity(read("rsa.p12"), "wrong")).rejects.toThrow("Check the password"); });
  it("refuses something else", async () => { await expect(openIdentity(new TextEncoder().encode("no").buffer as ArrayBuffer, "")).rejects.toThrow("could not be opened"); });
});

it("encodes numbers of an ECDSA signature without extra zeros", () => {
  const raw = new Uint8Array(64); raw[31] = 1; raw[32] = 0x80;
  const der = ecdsaToDer(raw);
  expect([...der.slice(0, 7)]).toEqual([0x30, 38, 2, 1, 1, 2, 33]);
  expect(der.length).toBe(40);
});
it("round-trips base64 for large data", () => { const d = new Uint8Array(100_000).map((_, i) => i % 251); expect(fromBase64(toBase64(d))).toEqual(d); });
