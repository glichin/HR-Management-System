// Proof 5: per-IP limit on sign-in attempts. Run "exhaust" in client-a, then
// "other" in client-b within the same minute.
import { check, finish, formLogin, Jar, PUBLIC, putUser, setupToken } from "./lib.ts";

const limit = Number(process.env.RATE_EVENTS ?? 20);
const password = "Proof-five-pass";
if (process.argv[2] === "exhaust") {
  const tok = await setupToken();
  await putUser(tok, { username: "p5_user", credentials: [{ type: "password", value: password }] });
  const codes: number[] = [];
  // A different username each time: Keycloak's own lockout never triggers.
  for (let i = 0; i < limit + 5; i++) codes.push((await formLogin(`p5_guess_${i}`, "Spring2026!", { "X-Forwarded-For": `198.51.100.${i + 1}` })).status);
  check(`first ${limit} attempts reach Keycloak`, codes.slice(0, limit).every((c) => c === 200), codes.join(" "));
  check("later attempts get 429, spoofed X-Forwarded-For makes no difference", codes.slice(limit).every((c) => c === 429));
  const r = await formLogin("p5_user", password);
  check("a right password from the limited address is also refused", r.status === 429);
  const t = await new Jar().fetch(`${PUBLIC}/auth/realms/hr/protocol/openid-connect/token`, { method: "POST", body: new URLSearchParams({ grant_type: "password" }) });
  check("the public token endpoint shares the limit", t.status === 429, `Retry-After: ${t.headers.get("retry-after")}`);
  check("pages still load for the limited address", (await new Jar().fetch(`${PUBLIC}/spike/health`)).status === 200);
} else if (process.argv[2] === "lockout") {
  // Keycloak's own per-user lockout. Needs a high RATE_EVENTS.
  await putUser(await setupToken(), { username: "p5_lock", credentials: [{ type: "password", value: password }] });
  for (let i = 0; i < 19; i++) await formLogin("p5_lock", "wrong");
  check("19 fast failures do not lock the user", (await formLogin("p5_lock", password)).ok);
  for (let i = 0; i < 20; i++) await formLogin("p5_lock", "wrong");
  check("20 failures lock the user, even with the right password", !(await formLogin("p5_lock", password)).ok);
  await new Promise((r) => setTimeout(r, 35_000));
  check("unlocked after 30 s", (await formLogin("p5_lock", password)).ok);
} else {
  const r = await formLogin("p5_user", password);
  check("another address still signs in", r.ok);
}
finish();
