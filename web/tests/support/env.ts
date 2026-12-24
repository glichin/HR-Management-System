import path from "node:path";
import { config } from "dotenv";

// Real environment variables win over the file.
config({ path: path.resolve(__dirname, "../stack.env"), quiet: true });

const env = (name: string): string => process.env[name] ?? "";

export const BASE_URL =
  process.env.PLAYWRIGHT_BASE_URL ?? `http://localhost:${env("WEB_PORT")}`;
export const DATABASE_URL =
  process.env.DATABASE_URL ??
  `postgresql://app:${env("APP_DB_PASSWORD")}@localhost:${env("E2E_DB_PORT")}/${env("APP_DB_NAME")}`;
export const DB_RESET = process.env.E2E_DB_RESET !== "0";
