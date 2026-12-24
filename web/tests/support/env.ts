import path from "node:path";
import { config } from "dotenv";

// Real environment variables win over the file.
config({ path: path.resolve(__dirname, "../stack.env"), quiet: true });

const env = (name: string): string => process.env[name] ?? "";

export const BASE_URL =
  process.env.PLAYWRIGHT_BASE_URL ?? `http://localhost:${env("WEB_PORT")}`;
export const KEYCLOAK_URL = `http://localhost:${env("KEYCLOAK_PORT")}/auth`;
export const KEYCLOAK_CLIENT_SECRET = env("KEYCLOAK_CLIENT_SECRET");
export const DATABASE_URL =
  process.env.DATABASE_URL ??
  `postgresql://hr_web_app:${env("WEB_DB_PASS")}@localhost:${env("E2E_DB_PORT")}/${env("WEB_DB_NAME")}`;
export const DB_RESET = process.env.E2E_DB_RESET !== "0";
