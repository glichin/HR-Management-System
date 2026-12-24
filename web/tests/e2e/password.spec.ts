import { trySignIn } from "../support/auth";
import { expect, test, users } from "../support/fixtures";

test.describe("Forced password change", () => {
  test("comes before the app opens, and unlocks it", async ({ app }) => {
    await app.page.goto("/profile");
    await app.login.expectOnPage();
    await app.login.signIn(users.fran.username, users.fran.password);
    await app.password.expectOnPage();

    // Leaving the page does not help: there is no session yet.
    await app.page.goto("/dashboard");
    await app.login.expectOnPage();
    await app.login.signIn(users.fran.username, users.fran.password);
    await app.password.expectOnPage();
    await app.password.change("short");
    await app.password.expectError("The password needs at least 8 characters.");
    await app.password.change("Brand-new-pass1", "Different-pass1");
    await app.password.expectError("The two passwords do not match.");
    await app.password.change(users.fran.username);
    await app.password.expectError("The password must not be your username.");

    await app.password.change("Fran-own-pass-2026");
    await expect(app.page).toHaveURL("/dashboard");
    await expect(app.shell.navLink("Apply for leave")).toBeVisible();
  });
});

test.describe("Change password", () => {
  test("asks for the current password first", async ({ employee }) => {
    await employee.page.goto("/dashboard");
    await employee.shell.chooseFromUserMenu("Change password");
    await employee.password.confirmCurrent("not-my-password");
    await employee.login.expectError(/Invalid (username or )?password/);
    await employee.page.goto("/dashboard");
    await expect(employee.page).toHaveURL("/dashboard");
  });

  test("the new password works, the old one does not, and the user is back where they were", async ({
    as,
  }) => {
    const next = "Chad-new-pass-2026";
    const chad = await as(users.chad);
    const elsewhere = await as(users.chad);
    await chad.page.goto("/profile");
    await chad.shell.chooseFromUserMenu("Change password");
    await chad.password.confirmCurrent(users.chad.password);
    await chad.password.expectOnPage();
    await chad.password.change(next);
    await expect(chad.page).toHaveURL("/profile");

    // The other device is signed out, in Keycloak too: it asks for the password.
    await expect
      .poll(
        async () =>
          (await elsewhere.page.context().request.get("/api/auth/me")).status(),
        { timeout: 20_000 },
      )
      .toBe(401);
    await elsewhere.page.goto("/dashboard");
    await elsewhere.login.expectOnPage();
    await chad.page.reload();
    await expect(chad.page).toHaveURL("/profile");

    const probe = (await as()).page.context();
    const { username, password } = users.chad;
    expect(await trySignIn(probe, username, password)).toBe("refused");
    expect(await trySignIn(probe, username, next)).toBe("signed-in");
  });
});
