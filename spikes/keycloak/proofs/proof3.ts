// Proof 3: username-only user, forced change of a temporary password, never
// asked for email or name.
import type { Page } from "playwright";
import { admin, check, closeBrowser, finish, must, newPage, putUser, sessionClaims, setupToken, submitLogin } from "./lib.ts";

const tok = await setupToken();
const username = "p3_new.starter";
const temp = "Temp-pass-2468";
const next = "My-own-pass-1357";
const id = await putUser(tok, { username, credentials: [{ type: "password", value: temp, temporary: true }] });

const asked = new Set<string>();
const pages: string[] = [];
async function record(page: Page) {
  pages.push((await page.locator("#kc-page-title").textContent().catch(() => null))?.trim() ?? page.url());
  for (const n of await page.locator("input:not([type=hidden]), select, textarea").evaluateAll((els) => els.map((e) => (e as HTMLInputElement).name || e.id))) asked.add(n);
}

const page = await newPage();
page.on("load", (p) => void record(p).catch(() => {}));
await submitLogin(page, username, temp);
check("temporary password leads to the update page, no session yet", (await page.locator("#password-new").count()) === 1 && (await sessionClaims(page)) === null);

async function change(a: string, b: string): Promise<string> {
  await page.locator("#password-new").fill(a);
  await page.locator("#password-confirm").fill(b);
  await page.locator("#kc-passwd-update-form [type=submit]").first().click();
  await page.waitForLoadState("networkidle");
  if ((await page.locator("#password-new").count()) === 0) return "";
  return (await page.locator("[id^=input-error], .pf-v5-c-alert, .alert-error").allTextContents()).join(" ").replace(/\s+/g, " ").trim();
}
for (const [why, a, b] of [
  ["7 characters", "short-7", "short-7"],
  ["129 characters", "x".repeat(129), "x".repeat(129)],
  ["equal to the username", username, username],
  ["mismatch", next, `${next}x`],
] as const) {
  const msg = await change(a, b);
  check(`new password refused: ${why}`, msg !== "", msg);
}
await page.goto("https://hr.proof.test/spike/me");
check("leaving the update page gives no app session", (await page.locator("body").innerText()).includes("no session"));
await submitLogin(page, username, temp).catch(async () => {
  // Keycloak resumes the same authentication and shows the update page directly.
});
check("the change is asked for again", (await page.locator("#password-new").count()) === 1);
check("new password accepted", (await change(next, next)) === "");
const claims = await sessionClaims(page);
check("signed in after the change", claims?.preferred_username === username, Object.keys(claims ?? {}));
check("no email or name in the ID token", !["email", "name", "given_name", "family_name"].some((k) => k in (claims ?? {})));

for (const [name, pw, ok] of [["old temporary password refused", temp, false], ["new password signs in directly", next, true]] as const) {
  await page.context().clearCookies();
  await submitLogin(page, username, pw);
  check(name, ((await sessionClaims(page)) !== null) === ok);
}
await page.waitForTimeout(300);
const allowed = ["username", "password", "password-new", "password-confirm", "logout-sessions"];
check("only username and password fields were ever shown", [...asked].every((f) => allowed.includes(f)), [...asked]);
console.log(`INFO  pages seen: ${[...new Set(pages)].join(" | ")}`);
const user = await must(await admin(tok, "GET", `/hr/users/${id}`));
check("Keycloak stores no email or name", !user.email && !user.firstName && !user.lastName && user.requiredActions.length === 0);
const cred = (await must(await admin(tok, "GET", `/hr/users/${id}/credentials`)))[0];
check("passwords set in Keycloak use our argon2 parameters", /"hashIterations":2/.test(cred.credentialData) && /19456/.test(cred.credentialData), cred.credentialData);
await closeBrowser();
finish();
