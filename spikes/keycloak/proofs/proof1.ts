// Proof 1: hashes from v1.0.1's own code verify in Keycloak after import.
import { hashPassword, verifyPassword } from "../v1.0.1/password.ts";
import { admin, check, closeBrowser, finish, must, newPage, putUser, sessionClaims, setupToken, submitLogin, toKeycloakCredential, token } from "./lib.ts";

const cases: Record<string, { password: string; wrong?: string }> = {
  ascii: { password: "correct horse 42" },
  min8: { password: "abcd123!" },
  symbols: { password: `<&>"'%+=;\\/?#{}$[]|~\`^` },
  spaces: { password: "  leading and trailing  ", wrong: "leading and trailing" },
  umlauts_nfc: { password: "Grüße-Straße".normalize("NFC"), wrong: "Grüße-Straße".normalize("NFD") },
  umlauts_nfd: { password: "Grüße-Straße".normalize("NFD"), wrong: "Grüße-Straße".normalize("NFC") },
  bengali: { password: "আমার-পাসওয়ার্ড" },
  cjk: { password: "正しい馬の電池ホッチキス" },
  emoji: { password: "🐴🔋📎✅ staple" },
  max_ascii: { password: "Aa1!".repeat(32), wrong: "Aa1!".repeat(32).slice(0, 127) },
  max_2byte: { password: "ü".repeat(128), wrong: "ü".repeat(127) },
  max_3byte: { password: "電".repeat(128), wrong: "電".repeat(127) + "雷" },
  max_emoji: { password: "🔋".repeat(64), wrong: "🔋".repeat(63) }, // 128 UTF-16 units
};

const tok = await setupToken();
const page = await newPage();

async function stored(id: string) {
  return (await must(await admin(tok, "GET", `/hr/users/${id}/credentials`))).map((c: any) => ({ id: c.id, createdDate: c.createdDate, data: c.credentialData }));
}

async function run(name: string, hash: string, password: string, wrongs: string[]) {
  const username = `p1_${name}`;
  const cred = toKeycloakCredential(hash);
  const id = await putUser(tok, { username, credentials: [cred] });
  const before = await stored(id);
  for (const w of wrongs) {
    await page.context().clearCookies();
    await submitLogin(page, username, w);
    const msg = (await page.locator("#input-error-username").textContent().catch(() => ""))?.trim();
    check(`${name}: wrong password refused`, (await sessionClaims(page)) === null && /Invalid username or password/.test(msg ?? ""), msg);
  }
  await page.context().clearCookies();
  await submitLogin(page, username, password);
  const claims = await sessionClaims(page);
  check(`${name}: right password signs in through the form`, claims?.preferred_username === username && claims?.sub === id, `${password.length} chars, ${Buffer.byteLength(password)} bytes`);
  check(`${name}: hash not replaced at sign-in`, JSON.stringify(await stored(id)) === JSON.stringify(before));
}

for (const [name, c] of Object.entries(cases)) {
  const hash = await hashPassword(c.password);
  if (!(await verifyPassword({ hash, password: c.password }))) throw new Error("v1.0.1 cannot verify its own hash");
  await run(name, hash, c.password, ["wrong password", ...(c.wrong ? [c.wrong] : [])]);
}

// A hash written to Postgres by the real v1.0.1 create-admin (see README).
if (process.env.DB_HASH) await run("db_row", process.env.DB_HASH, process.env.DB_PASSWORD!, ["wrong password"]);
else check("db_row: DB_HASH given", false);

// Controls: the test can fail.
const h = await hashPassword("control password");
const good = toKeycloakCredential(h);
const unpadded = { ...good, secretData: good.secretData.replaceAll("=", "") };
await putUser(tok, { username: "p1_unpadded", credentials: [unpadded] });
await page.context().clearCookies();
await submitLogin(page, "p1_unpadded", "control password");
check("control: unpadded base64 is refused, as the ADR says", (await sessionClaims(page)) === null);

// State carried over by the import.
await putUser(tok, { username: "p1_disabled", enabled: false, credentials: [good] });
await page.context().clearCookies();
await submitLogin(page, "p1_disabled", "control password");
check("disabled user cannot sign in", (await sessionClaims(page)) === null);
await putUser(tok, { username: "p1_mustchange", requiredActions: ["UPDATE_PASSWORD"], credentials: [good] });
await page.context().clearCookies();
await submitLogin(page, "p1_mustchange", "control password");
check("pending password change becomes the required action", (await sessionClaims(page)) === null && (await page.locator("#password-new").count()) === 1);

// Direct grants, through the realm's built-in public client.
const r = await token("hr", { grant_type: "password", client_id: "admin-cli", username: "p1_ascii", password: cases.ascii!.password });
check("direct password grant is off", !r.ok, `HTTP ${r.status}`);

await closeBrowser();
finish();
