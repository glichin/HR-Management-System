import { chromium, type Browser, type Page } from "playwright";

export const KC = process.env.KC_INTERNAL ?? "http://keycloak:8080/auth";
export const PUBLIC = process.env.PUBLIC_URL ?? "https://hr.proof.test";
// Caddy's `tls internal` certificate is not in any trust store.
process.env.NODE_TLS_REJECT_UNAUTHORIZED = "0";
process.removeAllListeners("warning");

// --- results ---------------------------------------------------------------
let failed = 0;
export function check(name: string, ok: boolean, detail: unknown = ""): void {
  if (!ok) failed++;
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail === "" ? "" : `  [${typeof detail === "string" ? detail : JSON.stringify(detail)}]`}`);
}
export function finish(): never {
  console.log(failed ? `\n${failed} check(s) FAILED` : "\nAll checks passed");
  process.exit(failed ? 1 : 0);
}

// --- admin API ---------------------------------------------------------------
export async function token(realm: string, form: Record<string, string>): Promise<Response> {
  return fetch(`${KC}/realms/${realm}/protocol/openid-connect/token`, {
    method: "POST",
    body: new URLSearchParams(form),
  });
}
export async function bootstrapToken(): Promise<string> {
  const r = await token("master", {
    grant_type: "password",
    client_id: "admin-cli",
    username: "bootstrap",
    password: process.env.KC_ADMIN_PASS!,
  });
  if (!r.ok) throw new Error(`bootstrap token: ${r.status} ${await r.text()}`);
  return (await r.json()).access_token;
}
/** Token of the service account that holds only `manage-users` and `view-events`. */
export async function setupToken(): Promise<string> {
  const r = await token("hr", {
    grant_type: "client_credentials",
    client_id: "hr-setup",
    client_secret: process.env.SETUP_CLIENT_SECRET!,
  });
  if (!r.ok) throw new Error(`setup token: ${r.status} ${await r.text()}`);
  return (await r.json()).access_token;
}
export async function admin(tok: string, method: string, path: string, body?: unknown): Promise<Response> {
  return fetch(`${KC}/admin/realms${path}`, {
    method,
    headers: { Authorization: `Bearer ${tok}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}
export async function must(r: Response): Promise<any> {
  const text = await r.text();
  if (!r.ok) throw new Error(`${r.status} ${r.url}: ${text}`);
  return text ? JSON.parse(text) : null;
}

// --- hash conversion (ADR-0013 section 5) ------------------------------------
const pad = (b64: string) => b64 + "=".repeat((4 - (b64.length % 4)) % 4);

export function toKeycloakCredential(phc: string) {
  const m = /^\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$([A-Za-z0-9+/]+)\$([A-Za-z0-9+/]+)$/.exec(phc);
  if (!m) throw new Error("not an argon2id v19 hash");
  const [, memory, iterations, parallelism, salt, hash] = m;
  return {
    type: "password",
    credentialData: JSON.stringify({
      algorithm: "argon2",
      hashIterations: Number(iterations),
      additionalParameters: {
        type: ["id"],
        version: ["1.3"],
        hashLength: [String(Buffer.from(hash!, "base64").length)],
        memory: [memory],
        parallelism: [parallelism],
      },
    }),
    secretData: JSON.stringify({ value: pad(hash!), salt: pad(salt!) }),
  };
}

/** Replaces the user, so that every proof can be repeated. Synthetic users only. */
export async function putUser(tok: string, user: { username: string } & Record<string, unknown>): Promise<string> {
  const find = async () => (await must(await admin(tok, "GET", `/hr/users?exact=true&username=${encodeURIComponent(user.username)}`)))[0];
  const old = await find();
  if (old) await must(await admin(tok, "DELETE", `/hr/users/${old.id}`));
  await must(await admin(tok, "POST", "/hr/users", { enabled: true, ...user }));
  return (await find()).id;
}

// --- real browser ------------------------------------------------------------
let browser: Browser | undefined;
export async function newPage(): Promise<Page> {
  browser ??= await chromium.launch();
  return (await browser.newContext({ ignoreHTTPSErrors: true, locale: "en-US" })).newPage();
}
export async function closeBrowser(): Promise<void> {
  await browser?.close();
}
/** Opens the login page through the app and submits the form in Chromium. */
export async function submitLogin(page: Page, username: string, password: string): Promise<void> {
  await page.goto(`${PUBLIC}/spike/login`);
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(password);
  await Promise.all([page.waitForLoadState("load"), page.locator("#kc-login").click()]);
  await page.waitForLoadState("networkidle");
}
export async function sessionClaims(page: Page): Promise<any | null> {
  if (!page.url().startsWith(`${PUBLIC}/spike/me`)) return null;
  return JSON.parse(await page.locator("body").innerText());
}

// --- the same form flow without a browser, for load and IP tests --------------
export class Jar {
  private c = new Map<string, string>();
  constructor(private extra: Record<string, string> = {}) {}
  async fetch(url: string, init: RequestInit = {}): Promise<Response> {
    const r = await fetch(url, {
      ...init,
      redirect: "manual",
      headers: { ...this.extra, ...(init.headers as object), cookie: [...this.c].map(([k, v]) => `${k}=${v}`).join("; ") },
    });
    for (const s of r.headers.getSetCookie()) {
      const [kv] = s.split(";");
      const i = kv!.indexOf("=");
      this.c.set(kv!.slice(0, i), kv!.slice(i + 1));
    }
    return r;
  }
}
export interface FormResult {
  ok: boolean;
  status: number;
  loginPageMs: number;
  postMs: number;
  totalMs: number;
}
export async function formLogin(username: string, password: string, extra: Record<string, string> = {}): Promise<FormResult> {
  const jar = new Jar(extra);
  const t0 = performance.now();
  let r = await jar.fetch(`${PUBLIC}/spike/login`);
  if (r.status !== 302) throw new Error(`login redirect: ${r.status}`);
  r = await jar.fetch(r.headers.get("location")!);
  const html = await r.text();
  const action = /<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"/.exec(html)?.[1]?.replaceAll("&amp;", "&");
  if (!action) throw new Error(`no login form: ${r.status}`);
  const t1 = performance.now();
  r = await jar.fetch(action, { method: "POST", body: new URLSearchParams({ username, password, credentialId: "" }) });
  const t2 = performance.now();
  const status = r.status;
  let ok = false;
  const loc = r.headers.get("location");
  if (status === 302 && loc?.includes("/spike/callback")) {
    r = await jar.fetch(loc);
    if (r.status === 303) {
      r = await jar.fetch(r.headers.get("location")!);
      ok = r.status === 200 && (await r.json()).preferred_username === username.toLowerCase();
    }
  }
  return { ok, status, loginPageMs: t1 - t0, postMs: t2 - t1, totalMs: performance.now() - t0 };
}
