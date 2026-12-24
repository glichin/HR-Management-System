// Runs in the migrator image: each SSL mode with node-postgres and with Prisma's
// migration engine, against the servers in modes.txt.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const { poolConfig } = await import("/app/src/db-connection.ts");
const pg = createRequire("/app/package.json")("pg");

async function app(env) {
  try {
    const client = new pg.Client(await poolConfig(env));
    try {
      await client.connect();
      await client.query("SELECT 1");
    } finally {
      await client.end();
    }
    return ["ok", ""];
  } catch (err) {
    return ["refused", err.message];
  }
}

function migrate(env) {
  const run = spawnSync("./node_modules/.bin/prisma", ["migrate", "status"], {
    cwd: "/app",
    env,
    encoding: "utf8",
  });
  const output = run.stdout + run.stderr;
  return /migrations? found/.test(output) && !/P1\d\d\d/.test(output)
    ? ["ok", ""]
    : ["refused", output];
}

let failed = false;
for (const line of readFileSync("/test/modes.txt", "utf8").trim().split(/\r?\n/)) {
  const [host, mode, ca, expected] = line.split(" ");
  const builtIn = host === "db";
  const env = {
    ...process.env,
    APP_DB_HOST: host,
    APP_DB_SSLMODE: mode,
    APP_DB_SSL_CA: ca === "ca" ? "/tls/ca.pem" : "",
    ...(builtIn && { APP_DB_NAME: "app", APP_DB_USER: "app" }),
  };
  for (const [name, [result, why]] of [
    ["node-postgres", await app(env)],
    ["prisma migrate", migrate(env)],
  ]) {
    const pass = result === expected;
    failed ||= !pass;
    console.log(`${pass ? "PASS" : "FAIL"}  ${name}: ${line}${pass ? "" : `\n${why}`}`);
  }
}
process.exit(failed ? 1 : 0);
