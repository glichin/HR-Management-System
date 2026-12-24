import "server-only";

import { PrismaPg } from "@prisma/adapter-pg";
import { PrismaClient, type Prisma } from "@/generated/prisma/client";
import { poolConfig } from "@/db-connection";
import { dbEnv } from "@/db-env";

export type Db = PrismaClient;
export type Tx = Prisma.TransactionClient;

const globalForPrisma = globalThis as unknown as { __hrPrisma?: PrismaClient };

/** Finds out how to connect at the first query, which sslmode=prefer needs. */
class AppDbAdapter extends PrismaPg {
  override async connect() {
    return new PrismaPg(await poolConfig(dbEnv)).connect();
  }
}

function createClient(): PrismaClient {
  return new PrismaClient({
    adapter: dbEnv.APP_DB_HOST
      ? new AppDbAdapter({})
      : new PrismaPg({ connectionString: dbEnv.DATABASE_URL }),
  });
}

export const db: PrismaClient = globalForPrisma.__hrPrisma ?? createClient();

if (dbEnv.NODE_ENV !== "production") globalForPrisma.__hrPrisma = db;
