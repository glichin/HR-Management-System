// Proof 6: slow requests through a Next.js proxy.ts rewrite.
import { check, finish } from "./lib.ts";
import { request } from "node:http";
import { request as requestTls } from "node:https";

// node:http, because fetch has its own 300 s header timeout and retries nothing we want to hide.
function post(base: string, seconds: number, bytes = 1000): Promise<{ s: number; status: number; body: string }> {
  const t = performance.now();
  const u = new URL(`${base}/next/slow?seconds=${seconds}`);
  return new Promise((resolve) => {
    const done = (status: number, body: string) => resolve({ s: Math.round((performance.now() - t) / 100) / 10, status, body: body.slice(0, 80) });
    const req = (u.protocol === "https:" ? requestTls : request)(u, { method: "POST", rejectUnauthorized: false, headers: { "content-type": "text/csv", "content-length": bytes } } as any, (r) => {
      let b = "";
      r.on("data", (d) => (b += d)).on("end", () => done(r.statusCode!, b)).on("error", (e) => done(0, String(e)));
    });
    req.on("error", (e) => done(0, String(e)));
    req.end(Buffer.alloc(bytes, "a"));
  });
}
const DEFAULT = "http://next-rewrite-default:3000";
const TUNED = "http://next-rewrite:3000";
const CADDY = "https://hr.proof.test";
const MB = 1024 * 1024;
const runs = [
  ["default setting, 20 s", DEFAULT, 20, 1000, true],
  ["default setting, 40 s is cut (control)", DEFAULT, 40, 1000, false],
  ["proxyTimeout 125 s, 40 s", TUNED, 40, 1000, true],
  ["proxyTimeout 125 s, 120 s", TUNED, 120, 1000, true],
  ["proxyTimeout 125 s, 120 s, through Caddy", CADDY, 120, 1000, true],
  ["proxyTimeout 125 s, 135 s is cut (control)", TUNED, 135, 1000, false],
  ["body of 5 MB arrives whole", TUNED, 1, 5 * MB, true],
  ["body of 9 MB arrives whole", TUNED, 1, 9 * MB, true],
] as const;
// Over Next's 10 MB buffer for proxied bodies. The CSV import allows 5 MB.
const big = post(TUNED, 1, 12 * MB).then((r) => `HTTP ${r.status} after ${r.s} s: ${r.body}`);
await Promise.all(
  runs.map(async ([name, base, sec, bytes, ok]) => {
    const r = await post(base, sec, bytes);
    check(name, ok ? r.status === 200 && r.body.includes(`"bytes":${bytes}`) : r.status !== 200, `HTTP ${r.status} after ${r.s} s: ${r.body}`);
  }),
);
console.log(`INFO  body of 12 MB: ${await big}`);
const spoof = await (await fetch(`${CADDY}/next/headers`, { headers: { "X-Forwarded-For": "203.0.113.66" } })).json();
console.log(`INFO  X-Forwarded-For seen by the API behind Caddy and the rewrite: ${spoof.headers["x-forwarded-for"]}`);
finish();
