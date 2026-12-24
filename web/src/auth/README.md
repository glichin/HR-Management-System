# web/src/auth (Security)

Who is signed in, for the parts of the backend that are still in TypeScript.
Signing in and out and passwords are not here: the Python API does that with
Keycloak ([ADR-0013](../../../docs/architecture/adr/0013-python-backend.md),
[api/README.md](../../../api/README.md#sign-in)).

## What to import

| Import                | What                                                                                                         |
| --------------------- | ------------------------------------------------------------------------------------------------------------ |
| `@/auth`              | `getSession`, `requireSession`, `requireRole`, `Role`, `AuthError`, `isAuthError`, and access tokens for MCP |
| `@/auth/paths`        | Paths, `signInUrl()`, `changePasswordUrl()`, `safeCallbackPath()`. Also for client components                |
| `@/auth/display-name` | `updateDisplayName`, for the CSV import                                                                      |

Everything else in this folder is internal.

```ts
// Protected page (Server Component)
const session = await requireRole(Role.HR_ADMIN, { onFail: "redirect" });

// Server actions: use defineAction, which calls requireRole/requireSession.
```

`onFail: "redirect"`: anonymous → `/login?callbackUrl=<path>`, wrong role →
`/forbidden`. Otherwise an `AuthError` with `UNAUTHENTICATED` or `FORBIDDEN`.
Layouts are not an authorization boundary: each page checks for itself.

## Sessions

The API sets the cookie `__Host-hr_session` with a random token and stores its
SHA-256 in `app_sessions`. `session.ts` reads that row on every request, with the
same checks as the API (`api/hr_api/auth.py`). There is no session if:

- the row is missing or has expired (7 days after the sign-in),
- `users.login_state` is not `ACTIVE`,
- `users.disabled_at` is set, or the employee is `TERMINATED`.

This code only reads sessions. A change to the rules must be made in both places.
A pending password change is not checked: Keycloak lets nobody in before it is
done.

## Sign-in, sign-out, change password

- `src/proxy.ts` passes exactly the paths in `PUBLIC_API_AUTH_PATHS` on to
  `API_INTERNAL_URL`. Everything else under `/api/auth` answers 404, above all
  `/api/auth/backchannel-logout`, which only Keycloak may call.
- `/login` opens the sign-in by itself, except with `?error=`. Then it shows what
  happened and waits for a click, or a failing sign-in would loop.
- Link to `signInUrl()` and `changePasswordUrl()` with `<a>`, not `<Link>`: they
  leave the app, and a prefetch would start a sign-in.
- Sign-out is a `fetch` with a redirect to `/login` afterwards. A form post would
  be blocked by our `form-action 'self'` when Keycloak has another origin.
- Server code calls the API with `callApi` (`src/server/api.ts`). It passes on the
  session cookie, `Origin` and `X-Forwarded-For`, and nothing else.

## Security headers (src/proxy.ts, security-headers.ts)

Every request the proxy matches (all routes except `_next/static`,
`_next/image`, `favicon.ico` and files with an extension) gets these
headers, on normal responses and on the proxy's redirects:

| Header                       | Value                                                                                                                                                                                                                                                                                                                                                                  |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Content-Security-Policy`    | `default-src 'self'; script-src 'self' 'nonce-<per request>' 'strict-dynamic'` (+ `'unsafe-eval'` only under `next dev`)`; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` (+ `upgrade-insecure-requests` in production over https) |
| `Strict-Transport-Security`  | `max-age=31536000; includeSubDomains`, production over https only                                                                                                                                                                                                                                                                                                      |
| `X-Content-Type-Options`     | `nosniff`                                                                                                                                                                                                                                                                                                                                                              |
| `Referrer-Policy`            | `strict-origin-when-cross-origin`                                                                                                                                                                                                                                                                                                                                      |
| `Permissions-Policy`         | `camera=(), microphone=(), geolocation=()`                                                                                                                                                                                                                                                                                                                             |
| `Cross-Origin-Opener-Policy` | `same-origin`                                                                                                                                                                                                                                                                                                                                                          |

How the nonce works (Next 16 CSP guide): the proxy puts the CSP on the
forwarded request too; Next.js reads the nonce from it and adds it to its
own scripts.

**Nonce request header: `x-nonce`** (constant `NONCE_HEADER` in
`@/auth/security-headers`). The proxy sets it on every matched request and
overwrites any client-sent value. Hand-written inline scripts read it in a
Server Component, preferably with the helper:

```ts
import { getCspNonce } from "@/auth/csp-nonce"; // = (await headers()).get("x-nonce") ?? undefined
const nonce = await getCspNonce();
```

Reading it also makes the page dynamic, as nonces require.

- **Scripts are nonce-only.** Any `<script>` without the nonce is blocked.
- **Styles allow `'unsafe-inline'`** (no nonce in `style-src`, since a
  nonce would make browsers ignore `'unsafe-inline'`): sonner injects a
  `<style>` element at runtime without a nonce, and React/shadcn use inline
  `style` attributes, which can't carry one.

**Caddy overlap** (docker/caddy/Caddyfile): Caddy also sets
`Strict-Transport-Security`, `X-Content-Type-Options` and `Referrer-Policy`
with the **same values**. Its `header` block is deferred (it contains a
`-Server` deletion), so Caddy's values replace ours: no duplicates, no
conflict. Caddy sets no CSP, Permissions-Policy or COOP, so those come only
from the app. No Caddyfile change is required. Optional for Platform:
static assets under `_next/static` bypass the proxy, so outside Caddy
(e.g. `next start` locally) they get no `nosniff`; adding it via
`next.config.ts` `headers()` would cover that.

## Tests

- Unit (no DB): `src/auth/*.test.ts`, `src/proxy.test.ts`.
- Integration (real Postgres): `tests/integration/auth/`. Needs a migrated
  throwaway database: the tests TRUNCATE the auth and employee tables.

```bash
DATABASE_URL=postgresql://…/hr_web_test API_INTERNAL_URL=http://localhost:8000 \
BETTER_AUTH_URL=http://localhost:3000 npm run test:integration
```
