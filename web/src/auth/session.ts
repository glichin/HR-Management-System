import "server-only";

import { createHash } from "node:crypto";
import { headers } from "next/headers";
import { redirect, unstable_rethrow } from "next/navigation";
import { cache } from "react";
import type { Role, RequireOptions, Session } from "@/contracts";
import { prisma } from "./db";
import { AuthError } from "./errors";
import { FORBIDDEN_PATH, LOGIN_PATH, SESSION_COOKIE } from "./paths";
import { isLockedOut, sessionUserSelect, toSessionUser } from "./session-user";

export { toRole } from "./session-user";

function logError(msg: string, err: unknown): void {
  console.error(
    JSON.stringify({
      level: "error",
      msg,
      error: err instanceof Error ? err.message : String(err),
    }),
  );
}

function sessionToken(requestHeaders: Headers): string | null {
  const prefix = `${SESSION_COOKIE}=`;
  const pair = (requestHeaders.get("cookie") ?? "")
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix));
  return pair?.slice(prefix.length) || null;
}

/**
 * Reads the session the API created at sign-in (table app_sessions), with the
 * API's checks (api/hr_api/sign_in/service.py and auth.py). Only the API
 * writes or deletes sessions.
 */
export async function loadSessionFromHeaders(
  requestHeaders: Headers,
): Promise<Session | null> {
  const token = sessionToken(requestHeaders);
  if (!token) return null;

  const row = await prisma.appSession.findFirst({
    where: {
      tokenHash: createHash("sha256").update(token).digest("hex"),
      expiresAt: { gt: new Date() },
    },
    select: { expiresAt: true, user: { select: sessionUserSelect } },
  });
  if (!row || isLockedOut(row.user)) return null;

  return {
    user: toSessionUser(row.user),
    expires: row.expiresAt.toISOString(),
  };
}

export const getSession = cache(async (): Promise<Session | null> => {
  try {
    return await loadSessionFromHeaders(await headers());
  } catch (err) {
    // Next dynamic-render and redirect signals must propagate.
    unstable_rethrow(err);
    logError("auth: getSession failed", err);
    return null;
  }
});

async function currentPath(): Promise<string | null> {
  try {
    const h = await headers();
    return h.get("x-hr-pathname");
  } catch (err) {
    unstable_rethrow(err);
    return null;
  }
}

async function failUnauthenticated(
  opts: RequireOptions | undefined,
): Promise<never> {
  if (opts?.onFail === "redirect") {
    const path = await currentPath();
    redirect(
      path
        ? `${LOGIN_PATH}?callbackUrl=${encodeURIComponent(path)}`
        : LOGIN_PATH,
    );
  }
  throw new AuthError("UNAUTHENTICATED");
}

export function checkAccess(
  session: Session | null,
  roles: readonly Role[] | null,
): "ok" | "unauthenticated" | "forbidden" {
  if (!session) return "unauthenticated";
  if (roles && !roles.includes(session.user.role)) return "forbidden";
  return "ok";
}

async function enforce(
  roles: readonly Role[] | null,
  opts: RequireOptions | undefined,
): Promise<Session> {
  const session = await getSession();
  const decision = checkAccess(session, roles);
  switch (decision) {
    case "ok":
      return session as Session;
    case "unauthenticated":
      return failUnauthenticated(opts);
    case "forbidden":
      if (opts?.onFail === "redirect") redirect(FORBIDDEN_PATH);
      throw new AuthError("FORBIDDEN");
  }
}

export function requireSession(opts?: RequireOptions): Promise<Session> {
  return enforce(null, opts);
}

export function requireRole(
  role: Role | readonly Role[],
  opts?: RequireOptions,
): Promise<Session> {
  const roles: readonly Role[] = typeof role === "string" ? [role] : role;
  return enforce(roles, opts);
}
