import { expect, test, users } from "../support/fixtures";

// Pictures of the sign-in pages for reviewers. CI uploads them.
const SIZES = {
  desktop: { width: 1280, height: 800 },
  phone: { width: 375, height: 812 },
};

for (const colorScheme of ["light", "dark"] as const) {
  for (const [size, viewport] of Object.entries(SIZES)) {
    test.describe(`${colorScheme}, ${size}`, () => {
      test.use({ colorScheme, viewport });

      test("sign-in and change-password pages", async ({ app }) => {
        const shoot = async (name: string) => {
          expect(
            await app.page.evaluate(
              () =>
                document.documentElement.scrollWidth <=
                document.documentElement.clientWidth,
            ),
            `${name} scrolls sideways`,
          ).toBe(true);
          await app.page.screenshot({
            path: `screenshots/${name}-${colorScheme}-${size}.png`,
            fullPage: true,
          });
        };

        await app.page.goto("/login?error=not_allowed");
        await expect(app.page.getByRole("alert").first()).toBeVisible();
        await shoot("login-error");
        await app.login.goto();
        // The app's typeface, from the theme and not from another site.
        expect(
          await app.page.evaluate(async () => {
            const fonts = await document.fonts.load("1rem Geist");
            return fonts.map((font) => font.status);
          }),
        ).toEqual(["loaded"]);
        await shoot("login");
        await app.login.signIn(users.jane.username, "wrong-password");
        await app.login.expectError("Invalid username or password.");
        await shoot("login-wrong-password");
        await app.login.signIn(users.jane.username, users.jane.password);
        await app.password.expectOnPage();
        await shoot("change-password");
        await app.password.change("short");
        await app.password.expectError(/at least 8 characters/);
        await shoot("change-password-error");
      });
    });
  }
}
