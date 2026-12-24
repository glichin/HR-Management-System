import { execFileSync } from "node:child_process";
import path from "node:path";

const REPO = path.resolve(__dirname, "../../../..");

/** Runs Docker Compose on the test stack (tests/compose.yml). */
function compose(...args: string[]): string {
  const files = ["-f", "docker-compose.yml", "-f", "web/tests/compose.yml"];
  return execFileSync(
    "docker",
    ["compose", "--env-file", "web/tests/stack.env", ...files, ...args],
    { cwd: REPO, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
  );
}

/** Gives every login in the database a fresh Keycloak user with its password. */
export function recreateKeycloakUsers(): void {
  compose("exec", "-T", "api", "python", "-m", "hr_api.dev_logins");
}

/** The job that every deploy runs. Returns its output. */
export function importUsers(): string {
  return compose("run", "--rm", "--no-deps", "-T", "import-users");
}

export function stopKeycloak(): void {
  compose("stop", "keycloak");
}

export function startKeycloak(): void {
  compose("up", "-d", "--no-deps", "--no-recreate", "--wait", "keycloak");
}
