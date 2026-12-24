import { expect, type Locator, type Page } from "@playwright/test";

import { expectHeading } from "./common";

/** Keycloak's pages, in our theme (docker/keycloak/theme). */
const KEYCLOAK_PAGE = /\/auth\/realms\/hr\//;

export class LoginPage {
  constructor(private readonly page: Page) {}

  username = (): Locator => this.page.getByLabel("Username");
  password = (): Locator => this.page.getByLabel("Password", { exact: true });
  submit = (): Locator => this.page.getByRole("button", { name: "Sign in" });

  /** The app opens Keycloak's page by itself. */
  async goto(path = "/login") {
    await this.page.goto(path);
    await this.expectOnPage();
  }

  async expectOnPage() {
    await expect(this.page).toHaveURL(KEYCLOAK_PAGE);
    await expectHeading(this.page, "Sign in");
    await expect(this.username()).toBeVisible();
  }

  async signIn(username: string, password: string) {
    await this.username().fill(username);
    await this.password().fill(password);
    await this.submit().click();
  }

  async expectError(text: string | RegExp) {
    await expect(this.page).toHaveURL(KEYCLOAK_PAGE);
    await expect(this.page.getByText(text)).toBeVisible();
  }
}

export class ChangePasswordPage {
  constructor(private readonly page: Page) {}

  current = (): Locator => this.page.getByLabel("Password", { exact: true });
  next = (): Locator => this.page.getByLabel("New password", { exact: true });
  confirm = (): Locator =>
    this.page.getByLabel("Repeat new password", { exact: true });

  /** Keycloak asks for the current password before a change. */
  async confirmCurrent(password: string) {
    await expect(this.page).toHaveURL(KEYCLOAK_PAGE);
    await expect(this.next()).toHaveCount(0);
    await this.current().fill(password);
    await this.page.getByRole("button", { name: "Sign in" }).click();
  }

  async expectOnPage() {
    await expect(this.page).toHaveURL(KEYCLOAK_PAGE);
    await expectHeading(this.page, "Choose a new password");
    await expect(this.next()).toBeVisible();
    // The API ends the other sessions, so Keycloak's checkbox is hidden.
    await expect(
      this.page.getByText("You will be signed out on your other devices."),
    ).toBeVisible();
    await expect(this.page.getByRole("checkbox")).toHaveCount(0);
  }

  async change(next: string, confirm = next) {
    await this.next().fill(next);
    await this.confirm().fill(confirm);
    await this.page.getByRole("button", { name: "Save" }).click();
  }

  async expectError(text: string | RegExp) {
    await expect(this.page).toHaveURL(KEYCLOAK_PAGE);
    await expect(this.page.getByText(text).first()).toBeVisible();
  }
}
