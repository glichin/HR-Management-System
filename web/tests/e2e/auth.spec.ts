import type { APIRequestContext } from "@playwright/test";

import { trySignIn } from "../support/auth";
import { expect, test, users } from "../support/fixtures";

const SESSION_COOKIE = "__Host-hr_session";

async function expectNoSession(request: APIRequestContext, cookie: string) {
  const headers = { cookie };
  expect((await request.get("/api/auth/me", { headers })).status()).toBe(401);
  // Next has begun the answer when it finds out, so it redirects in the page.
  const page = await request.get("/dashboard", { headers });
  const text = await page.text();
  expect(text).toContain("url=/login");
  expect(text).not.toContain("Account menu for");
}

test.describe("Sign-in", () => {
  test("HR admin signs in and lands on the dashboard, with one opaque cookie", async ({
    app,
    context,
  }) => {
    await app.login.goto();
    await app.login.signIn(users.admin.username, users.admin.password);
    await expect(app.page).toHaveURL("/dashboard");
    await expect(app.page.getByRole("heading", { level: 1 })).toHaveText(
      /^Welcome, Admin User$/,
    );

    const cookies = await context.cookies(new URL(app.page.url()).origin);
    const session = cookies.find((c) => c.name === SESSION_COOKIE);
    expect(session).toMatchObject({
      httpOnly: true,
      secure: true,
      sameSite: "Lax",
      path: "/",
    });
    // No Keycloak token reaches the browser (a JWT starts with "eyJ").
    expect(session!.value).toMatch(/^[\w-]{43}$/);
    const stored = await app.page.evaluate(() =>
      JSON.stringify([{ ...localStorage }, { ...sessionStorage }]),
    );
    expect(stored).not.toContain("eyJ");
  });

  test("employee signs in", async ({ app }) => {
    await app.login.goto();
    await app.login.signIn(users.john.username, users.john.password);
    await expect(app.page).toHaveURL("/dashboard");
    await expect(app.shell.navLink("Apply for leave")).toBeVisible();
  });

  test("wrong password and unknown user get the same refusal", async ({
    app,
  }) => {
    await app.login.goto();
    await app.login.signIn(users.john.username, "wrong-password");
    await app.login.expectError("Invalid username or password.");
    await app.login.signIn("nobody.here", "whatever-123");
    await app.login.expectError("Invalid username or password.");
    await app.page.goto("/dashboard");
    await app.login.expectOnPage();
  });

  test("a terminated employee cannot sign in", async ({ app }) => {
    await app.login.goto();
    await app.login.signIn(users.mary.username, users.mary.password);
    await app.login.expectError("This account is disabled.");
  });

  test("the username ignores case, the password does not", async ({
    context,
  }) => {
    const { password } = users.admin;
    expect(await trySignIn(context, "admin", password.toUpperCase())).toBe(
      "refused",
    );
    expect(await trySignIn(context, "ADMIN", password)).toBe("signed-in");
  });

  test("after sign-in the user returns to the page they asked for", async ({
    app,
  }) => {
    await app.page.goto("/employees?status=ALL");
    await app.login.expectOnPage();
    await app.login.signIn(users.admin.username, users.admin.password);
    await expect(app.page).toHaveURL("/employees?status=ALL");
  });

  test("a signed-in user opening /login goes to the dashboard", async ({
    hr,
  }) => {
    await hr.page.goto("/login");
    await expect(hr.page).toHaveURL("/dashboard");
  });
});

test.describe("Sign-in that failed", () => {
  for (const [error, title, retry] of [
    ["failed", "Sign-in was not completed", "Try again"],
    ["not_allowed", "This login can't be used", "Use another login"],
    ["unavailable", "Sign-in is not available right now", "Try again"],
    ["<b>other</b>", "Sign-in was not completed", "Try again"],
  ] as const) {
    test(`${error}: says what happened and waits for the user`, async ({
      app,
    }) => {
      const path = `/login?error=${encodeURIComponent(error)}`;
      await app.page.goto(path);
      await expect(app.page.getByText(title)).toBeVisible();
      await app.page.waitForLoadState("networkidle");
      await expect(app.page).toHaveURL(path);
      await app.page.getByRole("link", { name: retry }).click();
      await app.login.expectOnPage();
    });
  }

  test("a callback nobody started ends on that page, not in a loop", async ({
    app,
  }) => {
    await app.page.goto("/api/auth/callback?state=made-up&code=made-up");
    await expect(app.page).toHaveURL("/login?error=failed");
  });
});

test.describe("Access without a session", () => {
  test("protected pages lead to the sign-in, and remember the page", async ({
    app,
    request,
  }) => {
    for (const path of ["/dashboard", "/employees", "/profile"]) {
      const res = await request.get(path, { maxRedirects: 0 });
      expect(res.headers()["location"]).toContain(
        `/login?callbackUrl=${encodeURIComponent(path)}`,
      );
      await app.page.goto(path);
      await app.login.expectOnPage();
    }
  });

  test("a made-up session cookie is not a session", async ({ request }) => {
    await expectNoSession(request, `${SESSION_COOKIE}=made-up`);
  });

  test("only the API's sign-in routes are public", async ({
    request,
    baseURL,
  }) => {
    for (const path of [
      "/api/auth/backchannel-logout",
      "/api/auth/backchannel%2Dlogout",
      "/api/auth/sign-in/username",
      "/api/departments",
    ]) {
      const res = await request.post(path, {
        headers: { origin: baseURL! },
        form: { logout_token: "x" },
      });
      expect(res.status(), path).toBe(404);
    }
    expect((await request.get("/api/auth/me")).status()).toBe(401);
  });

  test("another site cannot sign a user out", async ({ employee }) => {
    const { request } = employee.page;
    for (const origin of ["https://evil.example", "null"]) {
      const res = await request.post("/api/auth/logout", {
        headers: { origin },
      });
      expect(res.status()).toBe(403);
    }
    await employee.page.goto("/dashboard");
    await expect(employee.page).toHaveURL("/dashboard");
  });
});

test.describe("Sign out", () => {
  test("ends the session and Keycloak's, so the password is asked again", async ({
    app,
    context,
    request,
  }) => {
    await app.login.goto();
    await app.login.signIn(users.john.username, users.john.password);
    await expect(app.page).toHaveURL("/dashboard");
    const cookie = (await context.cookies())
      .map((c) => `${c.name}=${c.value}`)
      .join("; ");

    await app.shell.signOut();
    await app.login.expectOnPage();
    await app.page.goto("/dashboard");
    await app.login.expectOnPage();

    // The old cookies are worth nothing, Keycloak's included.
    await expectNoSession(request, cookie);
    const old = (path: string) =>
      request.get(path, { headers: { cookie }, maxRedirects: 0 });
    const authorize = (await old("/api/auth/login")).headers()["location"]!;
    expect(await (await old(authorize)).text()).toContain('name="password"');
  });

  test("an open tab leads to the sign-in on its next click", async ({
    employee,
  }) => {
    await employee.page.goto("/dashboard");
    const other = await employee.page.context().newPage();
    await other.goto("/dashboard");
    await employee.shell.signOut();
    await employee.login.expectOnPage();
    await other.getByRole("link", { name: "Leave history" }).click();
    await expect(other.getByLabel("Username")).toBeVisible();
  });
});
