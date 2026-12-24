import { expect, type BrowserContext } from "@playwright/test";

import type { TestUser } from "./users";

let ipCounter = Math.floor(Math.random() * 60_000);

export function nextClientIp(): string {
  ipCounter = (ipCounter + 1) % 131_072;
  return `198.${18 + (ipCounter >> 16)}.${(ipCounter >> 8) & 255}.${ipCounter & 255}`;
}

export type SignInOutcome = "signed-in" | "refused" | "must-change-password";

/** Goes through Keycloak's sign-in form without a page, which is faster. */
export async function trySignIn(
  context: BrowserContext,
  username: string,
  password: string,
): Promise<SignInOutcome> {
  const form = await context.request.get("/api/auth/login");
  const action = /<form[^>]*\baction="([^"]+)"/.exec(await form.text())?.[1];
  if (!action) throw new Error(`No sign-in form at ${form.url()}`);
  const res = await context.request.post(action.replaceAll("&amp;", "&"), {
    form: { username, password },
  });
  if (new URL(res.url()).pathname === "/dashboard") return "signed-in";
  const page = await res.text();
  if (page.includes('name="password-new"')) return "must-change-password";
  if (page.includes('name="password"')) return "refused";
  throw new Error(`Unexpected page after sign-in: ${res.url()}`);
}

export async function signInViaApi(
  context: BrowserContext,
  user: TestUser,
): Promise<void> {
  expect(
    await trySignIn(context, user.username, user.password),
    `sign-in as ${user.username}`,
  ).toBe("signed-in");
}
