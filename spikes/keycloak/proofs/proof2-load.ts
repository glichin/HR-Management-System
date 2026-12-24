// Proof 2, load part: a burst of complete sign-ins at a fixed concurrency.
import { hashPassword } from "../v1.0.1/password.ts";
import { formLogin, putUser, setupToken, toKeycloakCredential } from "./lib.ts";

// usage: proof2-load.ts [users] [import | total sign-ins at concurrency 25]
const users = Number(process.argv[2] ?? 200);
const sustained = Number(process.argv[3]) || 0;
const password = "Burst-pass-2026";
if (process.argv[3] === "import") {
  const t = performance.now();
  for (let i = 0; i < users; i++) await putUser(await setupToken(), { username: `p2_user_${i}`, credentials: [toKeycloakCredential(await hashPassword(password))] });
  console.log(`imported ${users} users in ${((performance.now() - t) / 1000).toFixed(1)} s`);
  process.exit(0);
}
const q = (a: number[], p: number) => Math.round(a[Math.min(a.length - 1, Math.floor(a.length * p))]!);
for (const c of sustained ? [25] : [1, 10, 25, 50]) {
  const n = sustained || (c === 1 ? 50 : users);
  let next = 0, failed = 0;
  const post: number[] = [], total: number[] = [];
  const t = performance.now();
  await Promise.all(
    Array.from({ length: c }, async () => {
      while (next < n) {
        const r = await formLogin(`p2_user_${next++ % users}`, password).catch(() => null);
        if (!r?.ok) { failed++; continue; }
        post.push(r.postMs);
        total.push(r.totalMs);
      }
    }),
  );
  const s = (performance.now() - t) / 1000;
  post.sort((a, b) => a - b);
  total.sort((a, b) => a - b);
  console.log(`concurrency ${c}: ${n} sign-ins, ${failed} failed, ${s.toFixed(1)} s, ${(n / s).toFixed(1)}/s | password POST p50 ${q(post, 0.5)} p95 ${q(post, 0.95)} ms | whole flow p50 ${q(total, 0.5)} p95 ${q(total, 0.95)} max ${q(total, 1)} ms`);
}
