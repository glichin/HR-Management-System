import { readFileSync } from "node:fs";
import pg, { type PoolConfig } from "pg";

// Used by the app and, without the rest of src/, by prisma7.config.ts in the
// migrator image.

/** The database settings of docker-compose.yml. */
export interface AppDb {
  APP_DB_HOST?: string | undefined;
  APP_DB_PORT: number | string;
  APP_DB_NAME?: string | undefined;
  APP_DB_USER?: string | undefined;
  APP_DB_PASSWORD?: string | undefined;
  APP_DB_SSLMODE: string;
  APP_DB_SSL_CA?: string | undefined;
}

const SSL_MODES = ["disable", "prefer", "require", "verify-full"];
const badSslMode = (db: AppDb) =>
  new Error(
    `APP_DB_SSLMODE must be ${SSL_MODES.join(", ")}, not "${db.APP_DB_SSLMODE}"`,
  );

/**
 * For `prisma migrate`. Its engine knows only disable, prefer and require and
 * treats every other mode as prefer, so verify-full must be spelled out.
 */
export function migrationUrl(db: AppDb): string {
  if (!SSL_MODES.includes(db.APP_DB_SSLMODE)) throw badSslMode(db);
  const url = new URL(`postgresql://${db.APP_DB_HOST}:${db.APP_DB_PORT}`);
  url.username = encodeURIComponent(db.APP_DB_USER ?? "");
  url.password = encodeURIComponent(db.APP_DB_PASSWORD ?? "");
  url.pathname = encodeURIComponent(db.APP_DB_NAME ?? "");
  const verify = db.APP_DB_SSLMODE === "verify-full";
  url.searchParams.set("sslmode", verify ? "require" : db.APP_DB_SSLMODE);
  url.searchParams.set("sslaccept", verify ? "strict" : "accept_invalid_certs");
  return url.toString();
}

const ENCRYPT_ONLY = { rejectUnauthorized: false };

/** For node-postgres, with the modes as in libpq. Prefer tries both ways once. */
export async function poolConfig(db: AppDb): Promise<PoolConfig> {
  const config: PoolConfig = {
    host: db.APP_DB_HOST,
    port: Number(db.APP_DB_PORT),
    database: db.APP_DB_NAME,
    user: db.APP_DB_USER,
    password: db.APP_DB_PASSWORD,
  };
  switch (db.APP_DB_SSLMODE) {
    case "disable":
      return { ...config, ssl: false };
    case "require":
      return { ...config, ssl: ENCRYPT_ONLY };
    case "verify-full": {
      const ca = db.APP_DB_SSL_CA && readFileSync(db.APP_DB_SSL_CA, "utf8");
      return {
        ...config,
        ssl: { rejectUnauthorized: true, ...(ca ? { ca } : {}) },
      };
    }
    case "prefer":
      return {
        ...config,
        ssl: (await acceptsTls(config)) ? ENCRYPT_ONLY : false,
      };
    default:
      throw badSslMode(db);
  }
}

async function acceptsTls(config: PoolConfig): Promise<boolean> {
  const client = new pg.Client({
    ...config,
    ssl: ENCRYPT_ONLY,
    connectionTimeoutMillis: 5_000,
  });
  try {
    await client.connect();
    return true;
  } catch (err) {
    if (refusesTls(err)) return false;
    throw err;
  } finally {
    await client.end().catch(() => {});
  }
}

function refusesTls(err: unknown): boolean {
  if (!(err instanceof Error)) return false;
  // 28000: a pg_hba.conf that takes only unencrypted connections.
  return (
    err.message === "The server does not support SSL connections" ||
    ("code" in err && err.code === "28000")
  );
}
