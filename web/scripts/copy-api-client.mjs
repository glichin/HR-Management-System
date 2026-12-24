// Copies the generated client of the Python API (api/client) to
// src/generated/api. A copy, because Next only builds files below web/.
// Runs before dev, build, typecheck and the tests. In the Docker build there is
// no api/ folder: the Dockerfile puts the client in place itself.
import { cpSync, existsSync } from "node:fs";
import path from "node:path";

const web = path.resolve(import.meta.dirname, "..");
const source = path.join(web, "../api/client/src");
const target = path.join(web, "src/generated/api");

if (existsSync(source)) {
  cpSync(source, target, { recursive: true });
} else if (!existsSync(target)) {
  console.error(`The API client is missing: ${source}`);
  process.exit(1);
}
