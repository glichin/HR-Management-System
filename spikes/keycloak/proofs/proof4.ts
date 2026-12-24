// Proof 4. Mode "caddy": run in client-a and client-b with EXPECT_IP set.
// Mode "localhost": no Caddy, ports forwarded to localhost inside the client.
import { createServer, connect } from "node:net";
import { admin, check, closeBrowser, finish, formLogin, must, newPage, PUBLIC, putUser, sessionClaims, setupToken, submitLogin } from "./lib.ts";
import { request } from "node:https";

const mode = process.argv[2];
if (mode === "localhost") {
  for (const [port, host, to] of [[18080, "keycloak", 8080], [18000, "api", 8000]] as const) {
    createServer((c) => {
      const s = connect(to, host);
      c.pipe(s).pipe(c);
      c.on("error", () => s.destroy());
      s.on("error", () => c.destroy());
    }).listen(port, "127.0.0.1");
  }
}
const tok = await setupToken();
const username = `p4_${mode}_${process.env.EXPECT_IP?.split(".").pop() ?? ""}`;
const password = "Proof-four-pass";
const id = await putUser(tok, { username, credentials: [{ type: "password", value: password }] });
const lastIp = async (type: string) =>
  (await must(await admin(tok, "GET", `/hr/events?type=${type}&user=${id}&max=1`)))[0]?.ipAddress;

const page = await newPage();
const seen: string[] = [];
page.on("request", (r) => seen.push(new URL(r.url()).origin));
await submitLogin(page, username, password);
check(`${mode}: sign-in works in Chromium`, (await sessionClaims(page))?.sub === id, page.url());
check(`${mode}: issuer`, true, (await sessionClaims(page))?.iss);
console.log(`INFO  origins contacted: ${[...new Set(seen)].join(" ")}`);
await closeBrowser();

if (mode === "caddy") {
  const ip = process.env.EXPECT_IP!;
  check("Keycloak logs the client's own address", (await lastIp("LOGIN")) === ip, await lastIp("LOGIN"));
  const spoof = { "X-Forwarded-For": "203.0.113.66", Forwarded: "for=203.0.113.66", "X-Real-IP": "203.0.113.66" };
  check("sign-in with spoofed headers", (await formLogin(username, password, spoof)).ok);
  check("spoofed address not recorded for LOGIN", (await lastIp("LOGIN")) === ip, await lastIp("LOGIN"));
  await formLogin(username, "wrong", spoof);
  check("spoofed address not recorded for LOGIN_ERROR", (await lastIp("LOGIN_ERROR")) === ip, await lastIp("LOGIN_ERROR"));
  const h = await (await fetch(`${PUBLIC}/spike/headers`, { headers: spoof })).json();
  check("API behind Caddy gets one X-Forwarded-For entry", h.headers["x-forwarded-for"] === ip, h.headers["x-forwarded-for"]);
  console.log(`INFO  headers Caddy passes through unchanged: ${["forwarded", "x-real-ip"].filter((k) => h.headers[k]).join(", ") || "none"}`);

  // Straight to Keycloak on the internal network, from an untrusted peer.
  const direct = await fetch("http://keycloak:8080/auth/realms/hr/protocol/openid-connect/token", {
    method: "POST",
    headers: { "X-Forwarded-For": "203.0.113.77" },
    body: new URLSearchParams({ grant_type: "authorization_code", client_id: "hr-api", client_secret: process.env.API_CLIENT_SECRET!, code: "x", redirect_uri: "x" }),
  });
  const ev = (await must(await admin(tok, "GET", `/hr/events?type=CODE_TO_TOKEN_ERROR&max=1`)))[0];
  check("X-Forwarded-For from a peer other than Caddy is ignored", ev?.ipAddress === ip, `HTTP ${direct.status}, ${ev?.ipAddress}`);

  // What Caddy must not expose. Raw paths, so nothing is normalised first.
  const raw = (path: string) =>
    new Promise<number>((res, rej) => {
      request({ host: "hr.proof.test", path, rejectUnauthorized: false }, (r) => { r.resume(); res(r.statusCode!); }).on("error", rej).end();
    });
  for (const p of [
    "/auth/", "/auth/admin/", "/auth/admin/master/console/", "/auth/realms/master",
    "/auth/realms/master/protocol/openid-connect/token", "/auth/health", "/auth/metrics",
    "/auth/realms/hr/../master", "/auth/realms/hr/..%2fmaster", "/auth/realms/hr/%2e%2e/master",
    "/auth/realms/hr/..;/master", "/auth/resources/../admin/", "/auth/resources/..%2fadmin/",
    "/auth/realms/hr/../../admin/realms", "//auth/admin/", "/AUTH/admin/",
  ]) {
    const s = await raw(p);
    check(`not reachable through Caddy: ${p}`, s >= 400, `HTTP ${s}`);
  }
  console.log(`INFO  /auth/realms/hr/account/ : HTTP ${await raw("/auth/realms/hr/account/")}`);
}
finish();
