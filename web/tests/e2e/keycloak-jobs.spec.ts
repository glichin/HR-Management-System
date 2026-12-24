import pg from "pg";

import { trySignIn } from "../support/auth";
import {
  importUsers,
  startKeycloak,
  stopKeycloak,
} from "../support/db/keycloak-users";
import { DATABASE_URL } from "../support/env";
import { expect, test, users } from "../support/fixtures";
import { expectToast } from "../support/pages/common";
import { fullName } from "../support/users";

// Runs after all other tests, because it stops Keycloak (playwright.config.ts).
test.describe.configure({ mode: "serial", timeout: 240_000 });

const NOT_READY = "The login is not ready yet";

test("Keycloak is down: changes are kept, sign-in waits, a reset finishes the login", async ({
  hr,
  as,
}) => {
  const first = `Olga${Date.now().toString(36)}`;
  const name = `${first} Outage`;
  const raj = await as(users.raj);
  const visitor = await as();

  await hr.page.goto("/dashboard");

  stopKeycloak();
  try {
    // Who is signed in goes on working.
    await hr.employees.add({
      firstName: first,
      lastName: "Outage",
      dateOfBirth: "1996-11-11",
      maritalStatus: "Single",
      gender: "Female",
      department: "Finance",
      position: "Accountant",
      email: `${first.toLowerCase()}@example.com`,
      contactNo: "555-0199",
      country: "Canada",
      homeTown: "Ottawa",
    });
    await expect(
      hr.page.getByText(`Employee ${name} was added.`),
    ).toBeVisible();
    await expect(hr.page.getByText(NOT_READY)).toBeVisible();
    await hr.page.getByRole("link", { name: "View employee" }).click();
    await expect(hr.page.getByText(NOT_READY)).toBeVisible();

    // A termination counts at once.
    await hr.employees.openList();
    await hr.employees.terminate(fullName(users.raj));
    await expectToast(hr.page, `${fullName(users.raj)} was terminated.`);
    const me = await raj.page.context().request.get("/api/auth/me");
    expect(me.status()).toBe(401);

    // Its pages would not open, so the app says so.
    await visitor.page.goto("/dashboard");
    await expect(visitor.page).toHaveURL("/login?error=unavailable");
    await expect(
      visitor.page.getByText("Sign-in is not available right now"),
    ).toBeVisible();
    await hr.page.goto("/dashboard");
    await hr.shell.chooseFromUserMenu("Change password");
    await expect(hr.page).toHaveURL("/login?error=unavailable");
    await expect(
      hr.page.getByText("Your password can't be changed right now"),
    ).toBeVisible();
  } finally {
    startKeycloak();
  }

  // "Try again" works once Keycloak is back.
  await expect(async () => {
    await visitor.page.getByRole("link", { name: "Try again" }).click();
    await visitor.login.expectOnPage();
  }).toPass({ timeout: 30_000 });
  await hr.page.getByRole("link", { name: "Try again" }).click();
  await hr.password.confirmCurrent(users.admin.password);
  await hr.password.expectOnPage();
  await hr.page.goto("/dashboard");

  const probe = (await as()).page.context();
  const { username, password } = users.raj;
  const outcome = await trySignIn(probe, username, password).catch(String);
  expect(outcome).not.toBe("signed-in");
  expect((await probe.request.get("/api/auth/me")).status()).toBe(401);

  await hr.employees.openList();
  await hr.employees.row(name).getByRole("link", { name, exact: true }).click();
  const creds = await hr.employees.resetPassword(name);
  await expect(hr.page.getByText(NOT_READY)).toHaveCount(0);
  const olga = await as();
  await olga.login.goto();
  await olga.login.signIn(creds.username, creds.temporaryPassword);
  await olga.password.expectOnPage();
});

test("the import gives v1.0.x logins their old password, and changes nothing the second time", async ({
  as,
}) => {
  const id = Date.now().toString(36);
  const username = `vera.${id}`;
  const client = new pg.Client({ connectionString: DATABASE_URL });
  await client.connect();
  try {
    // As v1.0.x left them, with the password hash of another test user.
    await client.query(
      `WITH e AS (
         INSERT INTO employees (first_name, last_name, updated_at)
         VALUES ('Vera', 'Old', now()) RETURNING id
       ), u AS (
         INSERT INTO users (id, name, email, email_is_placeholder, username,
                            display_username, role, employee_id, updated_at)
         SELECT $1, 'Vera Old', $2 || '@users.invalid', true, $2, $2,
                'EMPLOYEE', e.id, now() FROM e RETURNING id
       )
       INSERT INTO accounts (id, account_id, provider_id, user_id, password, updated_at)
       SELECT $1, u.id, 'credential', u.id,
              (SELECT password FROM accounts WHERE user_id = 'qa-user-108'), now()
       FROM u`,
      [`old-${id}`, username],
    );
  } finally {
    await client.end();
  }

  expect(importUsers()).toContain("1 created, 0 linked, 0 without");
  expect(importUsers()).toContain("0 created, 0 linked, 0 without");
  const context = (await as()).page.context();
  expect(await trySignIn(context, username, users.lena.password)).toBe(
    "signed-in",
  );
});
