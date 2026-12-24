import "server-only";

import { headers } from "next/headers";
import type { AppError } from "@/generated/api";
import { createClient, type Client } from "@/generated/api/client";
import { env } from "@/env";
import { AuthError } from "@/auth/errors";
import { SESSION_COOKIE } from "@/auth/paths";
import { ServiceError } from "./errors-core";

/** A login change waits for Keycloak, so this is longer than the API's own limits. */
const TIMEOUT_MS = 60_000;

/** T as JSON: a branded string, such as IsoDate, is a string. */
type Json<T> = T extends string
  ? string extends T
    ? string
    : T extends { readonly __brand: string }
      ? string
      : T
  : T extends readonly (infer I)[]
    ? Json<I>[]
    : T extends object
      ? { [K in keyof T]: Json<T[K]> }
      : T;

type Result<T> = Promise<{
  data?: Json<T>;
  error?: AppError;
  response?: Response;
}>;

/** The caller's session, and what the API needs to check where a write is from. */
export async function forwardedHeaders(): Promise<Record<string, string>> {
  const incoming = await headers();
  const out: Record<string, string> = {};
  const cookie = incoming
    .get("cookie")
    ?.split(/; */)
    .find((c) => c.startsWith(`${SESSION_COOKIE}=`));
  if (cookie) out.cookie = cookie;
  for (const name of ["origin", "x-forwarded-for"]) {
    const value = incoming.get(name);
    if (value) out[name] = value;
  }
  return out;
}

/**
 * Calls the Python API (ADR-0013) as the signed-in user. Its errors become the
 * ones our own services throw, so pages and actions handle both alike.
 *
 *   await callApi<EmployeeDetail>((client) =>
 *     api.getEmployee({ client, path: { id } }),
 *   );
 */
export async function callApi<T>(
  request: (client: Client) => Result<T>,
): Promise<T> {
  const client = createClient({
    baseUrl: env.API_INTERNAL_URL,
    headers: await forwardedHeaders(),
    fetch: (input: RequestInfo | URL, init?: RequestInit) =>
      fetch(input, { ...init, signal: AbortSignal.timeout(TIMEOUT_MS) }),
    cache: "no-store",
  });
  const { data, error, response } = await request(client);
  if (response?.ok) return data as T;

  switch (error?.code) {
    case "UNAUTHENTICATED":
      throw new AuthError("UNAUTHENTICATED");
    case "VALIDATION":
    case "FORBIDDEN":
    case "NOT_FOUND":
    case "CONFLICT":
      throw new ServiceError(
        error.code,
        error.message,
        error.fieldErrors ?? undefined,
      );
    default:
      // INTERNAL, or no answer from the API at all.
      throw new Error(
        `The API failed: ${response?.status ?? "no answer"}`,
        response ? undefined : { cause: error },
      );
  }
}
