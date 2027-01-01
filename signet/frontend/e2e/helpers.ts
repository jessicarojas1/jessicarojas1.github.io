import { createHmac } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect } from "@playwright/test";
import type { Page } from "@playwright/test";

export const ADMIN = "admin@example.com";
export const FIRST = "first-password-for-tests"; // set by serve.sh
export const PASSWORD = "a-longer-password-for-tests";
const MAIL = join(import.meta.dirname, ".state", "mail");

// On disk, because Playwright starts a new process after a failed test.
const CODES = join(import.meta.dirname, ".state", "codes.json");
export const keepCodes = (codes: string[]) => writeFileSync(CODES, JSON.stringify(codes));
export function nextCode(): string {
  const [code, ...rest] = JSON.parse(readFileSync(CODES, "utf8")) as string[];
  keepCodes(rest);
  return code!;
}

/** One page with real text, built here so that the tests need no binary file. */
export function pdf(text: string): Buffer {
  const draw = `BT /F1 18 Tf 72 720 Td (${text}) Tj ET`;
  const parts = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${draw.length} >>\nstream\n${draw}\nendstream`, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"];
  let out = "%PDF-1.7\n";
  const at = parts.map((p, i) => { const here = out.length; out += `${i + 1} 0 obj\n${p}\nendobj\n`; return here; });
  const table = out.length;
  out += `xref\n0 6\n0000000000 65535 f \n${at.map((n) => `${String(n).padStart(10, "0")} 00000 n \n`).join("")}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${table}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

/** The plain text of the newest email to this person that matches. Waits for the worker. */
export async function mail(to: string, match: RegExp): Promise<string> {
  let found = "";
  await expect.poll(() => {
    const all = readdirSync(MAIL).filter((f) => f.endsWith(".eml")).map((f) => readFileSync(join(MAIL, f), "utf8"));
    found = all.filter((m) => m.includes(`To: ${to}`)).map((m) => match.exec(m.split("Content-Type: text/html")[0]!)?.[1]).filter(Boolean).at(-1) ?? "";
    return found;
  }, { timeout: 30_000, message: `an email to ${to}` }).not.toBe("");
  return found;
}

/** The code an authenticator app would show (RFC 6238). */
export function totp(key: string): string {
  const bits = [...key.replace(/[\s=]/g, "")].map((c) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0")).join("");
  const secret = Buffer.from((bits.match(/.{8}/g) ?? []).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const mac = createHmac("sha1", secret).update(counter).digest();
  return String((mac.readUInt32BE(mac.at(-1)! & 15) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

/** Automated WCAG 2.2 A and AA rules, in light and dark. People still have to check the rest. */
export async function accessible(page: Page, where: string) {
  await expect(page.locator("h1").first()).toBeAttached();
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]).analyze();
    expect.soft(violations.map((v) => `${v.id}: ${v.nodes.slice(0, 3).map((n) => `${n.html.slice(0, 160)} (${n.any[0]?.message ?? n.failureSummary})`).join(" | ")}`), `${where}, ${colorScheme}`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: "light" });
}

export async function signIn(page: Page, password = PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(ADMIN);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}
