import "dotenv/config";
import { defineConfig } from "prisma/config";
import { migrationUrl } from "./src/db-connection";

const env = process.env;

function databaseUrl(): string {
  if (!env.APP_DB_HOST) return env.DATABASE_URL ?? "";
  // The engine's own option for a CA, sslcert, reads only the first certificate
  // of a file. OpenSSL reads them all.
  if (env.APP_DB_SSL_CA) env.SSL_CERT_FILE = env.APP_DB_SSL_CA;
  return migrationUrl({
    ...env,
    APP_DB_PORT: env.APP_DB_PORT || "5432",
    APP_DB_SSLMODE: env.APP_DB_SSLMODE || "prefer",
  });
}

export default defineConfig({
  schema: "prisma/schema.prisma",
  migrations: {
    path: "prisma/migrations",
    seed: "tsx prisma/seed.ts",
  },
  datasource: {
    url: databaseUrl(),
  },
});
