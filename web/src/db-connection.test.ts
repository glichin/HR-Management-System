import { describe, expect, it } from "vitest";
import { migrationUrl, poolConfig, type AppDb } from "./db-connection";

const PASSWORD = "p@ss:/?#%25&= '\"\\$x+ü";
const db: AppDb = {
  APP_DB_HOST: "db.example.com",
  APP_DB_PORT: 5432,
  APP_DB_NAME: "app",
  APP_DB_USER: "app@corp",
  APP_DB_PASSWORD: PASSWORD,
  APP_DB_SSLMODE: "require",
};

describe("migrationUrl", () => {
  it("keeps special characters", () => {
    const url = new URL(migrationUrl(db));
    expect(decodeURIComponent(url.password)).toBe(PASSWORD);
    expect(decodeURIComponent(url.username)).toBe("app@corp");
    expect([url.host, url.pathname]).toEqual(["db.example.com:5432", "/app"]);
  });

  it.each([
    ["disable", "disable", "accept_invalid_certs"],
    ["prefer", "prefer", "accept_invalid_certs"],
    ["require", "require", "accept_invalid_certs"],
    ["verify-full", "require", "strict"],
  ])("%s", (mode, sslmode, sslaccept) => {
    const url = new URL(migrationUrl({ ...db, APP_DB_SSLMODE: mode }));
    expect(Object.fromEntries(url.searchParams)).toEqual({
      sslmode,
      sslaccept,
    });
  });

  it("refuses a mode the engine would treat as prefer", () => {
    expect(() => migrationUrl({ ...db, APP_DB_SSLMODE: "verify-ca" })).toThrow(
      "verify-ca",
    );
  });
});

describe("poolConfig", () => {
  it("encrypts from require on and checks the certificate for verify-full", async () => {
    const ssl = async (mode: string) =>
      (await poolConfig({ ...db, APP_DB_SSLMODE: mode })).ssl;
    expect(await ssl("disable")).toBe(false);
    expect(await ssl("require")).toEqual({ rejectUnauthorized: false });
    expect(await ssl("verify-full")).toEqual({ rejectUnauthorized: true });
    await expect(ssl("verify_full")).rejects.toThrow("verify_full");
  });
});
