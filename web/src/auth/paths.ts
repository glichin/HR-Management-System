export const LOGIN_PATH = "/login";
export const DASHBOARD_PATH = "/dashboard";
export const FORBIDDEN_PATH = "/forbidden";

/** Set by the API (api/hr_api/sign_in/flow.py). Holds a random token. */
export const SESSION_COOKIE = "__Host-hr_session";

/**
 * The API's sign-in routes that browsers may call, through proxy.ts. Every
 * other path under /api/auth answers 404, above all /backchannel-logout,
 * which is for Keycloak only.
 */
export const PUBLIC_API_AUTH_PATHS: readonly string[] = [
  "/api/auth/login",
  "/api/auth/callback",
  "/api/auth/change-password",
  "/api/auth/logout",
  "/api/auth/me",
];

export const SIGN_OUT_PATH = "/api/auth/logout";

function withReturnTo(route: string, path: string | null | undefined): string {
  const safe = safeCallbackPath(path);
  return safe ? `${route}?returnTo=${encodeURIComponent(safe)}` : route;
}

/** Opens Keycloak's sign-in page. Navigate to it, never fetch or prefetch it. */
export const signInUrl = (returnTo?: string | null) =>
  withReturnTo("/api/auth/login", returnTo);

/** Opens Keycloak's change-password page. Navigate to it, as above. */
export const changePasswordUrl = (returnTo?: string | null) =>
  withReturnTo("/api/auth/change-password", returnTo);

export function safeCallbackPath(
  value: string | null | undefined,
): string | null {
  if (!value) return null;
  if (!value.startsWith("/")) return null;
  if (value.startsWith("//") || value.startsWith("/\\")) return null;
  if (/[\u0000-\u001f\u007f]/.test(value)) return null;
  if (value === LOGIN_PATH || value.startsWith(`${LOGIN_PATH}?`)) return null;
  return value;
}
