import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { FIRST, PASSWORD, accessible, keepCodes, mail, nextCode, pdf, signIn, totp } from "./helpers";

// The tests build on each other, in this order.

const SIGNER = "pat@partner.test";
let problems: string[] = [];

test.beforeEach(({ page }) => {
  problems = [];
  page.on("pageerror", (e) => problems.push(`error: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error" && /content security policy/i.test(m.text())) problems.push(m.text()); });
});
test.afterEach(() => expect(problems, "script errors or blocked content").toEqual([]));

test("the first administrator has to choose a password", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await accessible(page, "sign-in");
  await signIn(page, "not-the-right-password");
  await expect(page.getByRole("alert")).toBeVisible();
  await signIn(page, FIRST);
  await accessible(page, "new password");
  await page.getByLabel("Current password").fill(FIRST);
  await page.getByLabel(/^New password/).fill(PASSWORD);
  await page.getByLabel("Repeat the new password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save and continue" }).click();
  await expect(page.getByRole("heading", { name: "Set up two-step sign-in" })).toBeVisible();
});

test("two-step sign-in has to be set up and is then asked for", async ({ page }) => {
  await signIn(page);
  await expect(page.getByRole("heading", { name: "Set up two-step sign-in" })).toBeVisible();
  await page.goto("/documents");
  const dialog = page.getByRole("main");
  await expect(dialog.getByRole("heading", { name: "Set up two-step sign-in" })).toBeVisible();
  await dialog.getByLabel("Your password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Continue" }).click();
  await dialog.getByText("Cannot scan it?").click();
  await accessible(page, "two-step setup");
  const key = (await dialog.locator("details code").textContent())!;
  await dialog.getByLabel("Code from the app").fill(totp(key));
  await dialog.getByRole("button", { name: "Turn on" }).click();
  await expect(dialog.getByRole("list", { name: "Recovery codes" }).getByRole("listitem").first()).toBeVisible();
  keepCodes(await dialog.getByRole("listitem").allTextContents());
  await accessible(page, "recovery codes");
  await dialog.getByRole("button", { name: "I have saved them" }).click();
  await expect(page.getByRole("heading", { name: "Set up two-step sign-in" })).toBeHidden();

  await page.context().clearCookies();
  await signIn(page);
  const code = page.getByLabel("Code");
  await expect(code).toBeVisible();
  await accessible(page, "second step");
  await code.fill("000000");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await code.fill(nextCode());
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();
});

test("a document is prepared, signed by somebody outside, and verified", async ({ page, browser }) => {
  await second(page);
  await page.getByRole("button", { name: "New document" }).click();
  const dialog = page.getByRole("dialog");
  await accessible(page, "upload");
  await dialog.locator("input[type=file]").setInputFiles({ name: "Agreement.pdf", mimeType: "application/pdf", buffer: pdf("Agreement between two companies") });
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(page).toHaveURL(/\/documents\/[0-9a-f-]{36}$/);
  const url = page.url();

  await page.goto(`${url}/prepare`);
  await page.getByRole("button", { name: "Add somebody by email" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Pat Partner");
  await page.getByLabel("Email", { exact: true }).fill(SIGNER);
  await accessible(page, "people");
  await page.getByRole("button", { name: "Continue to fields" }).click();
  const tool = page.getByRole("button", { name: "Signature", exact: true });
  await expect(page.getByLabel(/^Page 1/).first()).toBeVisible();
  await tool.focus();
  await page.keyboard.press("Enter"); // the way without a mouse
  await expect(page.getByText("All changes saved")).toBeVisible();
  await accessible(page, "field editor");
  await page.getByRole("button", { name: "3. Review and send" }).click();
  await accessible(page, "review and send");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page).toHaveURL(url);
  await accessible(page, "sent document");

  // The signer has a phone, no account, and only the email.
  const phone = await browser.newContext({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true });
  const theirs = await phone.newPage();
  const link = await mail(SIGNER, /(http:\/\/localhost:\d+\/s#\S+)/);
  await theirs.goto(link);
  await theirs.getByRole("button", { name: "Email me a code" }).click();
  await accessible(theirs, "identity check");
  await theirs.getByLabel("Code from the email").fill(await mail(SIGNER, /^\D*\b(\d{6})\b/m));
  await theirs.getByRole("button", { name: "Continue" }).click();
  await expect(theirs.getByLabel("I have read this and agree")).toBeVisible();
  await accessible(theirs, "consent");
  await theirs.getByLabel("I have read this and agree").check();
  await theirs.getByRole("button", { name: "Open the document" }).click();
  await expect(theirs.getByText("0 of 1 required")).toBeVisible();
  await accessible(theirs, "signing");
  await theirs.getByRole("button", { name: /^Add your signature/ }).click();
  await accessible(theirs, "signature dialog");
  await theirs.getByRole("button", { name: "Use this signature" }).click();
  await expect(theirs.getByText("1 of 1 required")).toBeVisible();
  const wide = await theirs.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect.soft(wide, "the signing page scrolls sideways on a phone").toBeLessThanOrEqual(0);
  await theirs.getByRole("button", { name: "Sign", exact: true }).click();
  await theirs.getByRole("dialog").getByRole("button", { name: "Sign", exact: true }).click();
  await expect(theirs.getByRole("heading", { name: "Document completed" })).toBeVisible({ timeout: 30_000 });
  await accessible(theirs, "finished");
  const got = theirs.waitForEvent("download");
  await theirs.getByRole("button", { name: "Download document" }).click();
  const file = { name: "signed.pdf", mimeType: "application/pdf", buffer: readFileSync(await (await got).path()) };
  await phone.close();

  // The downloaded file is the one Signet knows, and a changed one is not.
  await page.goto("/verify");
  await page.getByLabel("PDF file").setInputFiles(file);
  await expect(page.getByText("This file is an unchanged version of")).toBeVisible();
  await accessible(page, "verified file");
  await page.getByLabel("PDF file").setInputFiles({ name: "other.pdf", mimeType: "application/pdf", buffer: pdf("Something else") });
  await expect(page.getByText("This exact file is not one of the documents that you can see.")).toBeVisible();
});

test("every page passes the accessibility rules on a desktop and a phone", async ({ page }) => {
  test.setTimeout(240_000);
  await second(page);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const admin = await page.getByRole("navigation", { name: "Administration" }).getByRole("link").evaluateAll((l) => l.map((a) => a.getAttribute("href")!));
  expect(admin.length).toBeGreaterThan(10);
  for (const path of ["/", "/tasks", "/inbox", "/documents", "/templates", "/workflows", "/reports", "/profile", "/check", ...admin]) {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator(".skeleton")).toHaveCount(0);
    await accessible(page, path);
    await page.setViewportSize({ width: 375, height: 812 });
    await accessible(page, `${path} on a phone`);
    expect.soft(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${path} scrolls sideways on a phone`).toBeLessThanOrEqual(0);
  }
});

test("legal texts, document rules and signer data are managed by an administrator", async ({ page }) => {
  await second(page);
  await page.goto("/admin/legal");
  await expect(page.getByText("No legal review is recorded.")).toBeVisible();
  await page.getByLabel("Contact for legal and privacy questions").fill("legal@signet.test");
  await page.getByRole("button", { name: "Start from the draft" }).click();
  await page.getByRole("button", { name: "Save texts" }).click();
  await expect(page.getByText("Texts saved.")).toBeVisible();
  await page.getByText("What signers see now: privacy").click();
  await expect(page.getByRole("region", { name: "What signers see now: privacy" })).toContainText("Contact legal@signet.test");
  await page.getByRole("button", { name: "Record a review" }).click();
  await accessible(page, "record a review");
  await page.getByLabel("Who reviewed it?").fill("Lee Lawyer");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText(/^Reviewed by/)).toBeVisible();

  await page.getByRole("button", { name: "Kinds of documents" }).click();
  await accessible(page, "document rules");
  await page.getByRole("button", { name: "Add rule" }).click();
  await accessible(page, "add rule");
  await page.getByLabel("Name", { exact: true }).fill("Board minutes");
  await page.getByLabel(/^Words or phrases/).fill("board minutes");
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page.getByRole("cell", { name: "board minutes", exact: true })).toBeVisible();
  await expect(page.getByText("changed after the last review")).toBeVisible();
  for (const name of ["Signer data", "Earlier texts", "Requests about a person"]) {
    await page.getByRole("button", { name }).click();
    await expect(page.locator(".skeleton")).toHaveCount(0);
    await accessible(page, name);
  }
  await page.getByLabel("Email address").fill(SIGNER);
  await page.getByLabel("Reason").fill("Request 1");
  const file = page.waitForEvent("download");
  await page.getByRole("button", { name: "Create file" }).click();
  const got = JSON.parse(readFileSync(await (await file).path(), "utf8")) as { taken_part_in: unknown[] };
  expect(got.taken_part_in).toHaveLength(1);
});

test("unusual documents, paper copies and withdrawn consent", async ({ page, browser }) => {
  const signer = "sam@partner.test";
  await second(page);
  await page.getByRole("button", { name: "New document" }).click();
  const upload = page.getByRole("dialog");
  await upload.locator("input[type=file]").setInputFiles({ name: "Last will of Alex.pdf", mimeType: "application/pdf", buffer: pdf("Last will") });
  await upload.getByRole("button", { name: "Upload" }).click();
  await expect(page).toHaveURL(/\/documents\/[0-9a-f-]{36}$/);
  const url = page.url();
  await page.goto(`${url}/prepare`);
  await page.getByRole("button", { name: "Add somebody by email" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Sam Signer");
  await page.getByLabel("Email", { exact: true }).fill(signer);
  await page.getByRole("button", { name: "Continue to fields" }).click();
  await expect(page.getByLabel(/^Page 1/).first()).toBeVisible();
  await page.getByRole("button", { name: "Signature", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.getByRole("button", { name: "3. Review and send" }).click();

  const send = page.getByRole("button", { name: "Send", exact: true });
  const warning = page.getByRole("dialog", { name: "Is an electronic signature allowed?" });
  await send.click();
  await expect(warning).toContainText("Wills and trusts");
  await accessible(page, "document rule warning");
  await warning.getByRole("button", { name: "Do not send" }).click();
  await expect(page.getByText("The document was not sent.")).toBeVisible();
  await send.click();
  await warning.getByRole("button", { name: "It is allowed, send" }).click();
  await expect(page).toHaveURL(url);

  const phone = await browser.newContext({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true });
  const theirs = await phone.newPage();
  await theirs.goto(await mail(signer, /(http:\/\/localhost:\d+\/s#\S+)/));
  await theirs.getByRole("button", { name: "Email me a code" }).click();
  await theirs.getByLabel("Code from the email").fill(await mail(signer, /^\D*\b(\d{6})\b/m));
  await theirs.getByRole("button", { name: "Continue" }).click();
  await theirs.getByRole("button", { name: "Ask for a paper copy" }).click();
  await accessible(theirs, "ask for paper");
  await theirs.getByLabel("Where should it be sent, or what do you need?").fill("1 Example Street");
  await theirs.getByRole("button", { name: "Send request" }).click();
  await expect(theirs.getByText("The sender was told that you need a paper copy.")).toBeVisible();
  const agree = theirs.getByLabel("I have read this and agree");
  await agree.check();
  await theirs.getByRole("button", { name: "Open the document" }).click();
  await theirs.getByRole("button", { name: "Other options" }).click();
  await theirs.getByRole("button", { name: "Withdraw consent" }).click();
  await accessible(theirs, "withdraw consent");
  await theirs.getByLabel("Message to the sender").fill("I prefer paper");
  await theirs.getByRole("dialog").getByRole("button", { name: "Withdraw consent" }).click();
  await expect(agree).toBeVisible(); // signing needs a new agreement
  await expect(agree).not.toBeChecked();
  await phone.close();
});

test("the administrator checks the installation", async ({ page }) => {
  await second(page);
  await page.goto("/admin/health");
  await page.getByRole("button", { name: "Check now" }).click();
  const found = page.getByRole("list", { name: "Results" }).getByRole("listitem");
  await expect(found).toHaveCount(9, { timeout: 60_000 });
  for (const part of ["Database account", "Background worker", "Document storage"]) await expect(found.filter({ hasText: part })).toContainText("Works");
  await expect(found.filter({ hasText: "Organization seal" })).toContainText("Not set up");
  await accessible(page, "installation check");
});

test("a passkey replaces password and code", async ({ page, browserName }) => {
  test.skip(browserName !== "chromium", "only Chromium can simulate a device");
  const device = await page.context().newCDPSession(page);
  await device.send("WebAuthn.enable");
  await device.send("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  await second(page);
  await page.goto("/profile");
  await page.getByRole("button", { name: "Add passkey" }).click();
  await accessible(page, "add passkey");
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Name/).fill("Test laptop");
  await dialog.getByLabel("Your password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("Test laptop", { exact: true })).toBeVisible();
  await accessible(page, "passkeys");

  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByRole("button", { name: "Sign in with a passkey" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();

  await page.goto("/profile");
  await page.getByRole("button", { name: "Remove Test laptop" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByText("No passkeys yet")).toBeVisible();
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByRole("button", { name: "Sign in with a passkey" }).click();
  await expect(page.getByRole("alert")).toContainText("Sign in with your password");
});

test("the metrics need their token", async ({ request }) => {
  expect((await request.get("/metrics")).status()).not.toBe(200);
  const got = await request.get("/metrics", { headers: { Authorization: "Bearer browser-tests-metrics-token" } });
  expect(got.status()).toBe(200);
  expect(await got.text()).toContain("# TYPE signet_");
});

async function second(page: Page) {
  await signIn(page);
  await page.getByLabel("Code").fill(nextCode());
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();
}
