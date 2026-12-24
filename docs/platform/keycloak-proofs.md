# Keycloak proofs (ADR-0013, phase 0)

Owner: Security / Platform. Run on 2026-12-24 with Keycloak 26.8.4.
Scripts: [`spikes/keycloak/`](../../spikes/keycloak/README.md).

**All six proofs pass.** Nobody needs a password reset. ADR-0013 needs the
changes listed [at the end](#changes-adr-0013-needs). Most are Keycloak
defaults that do not match what the ADR describes.

| # | Proof | Result | Key evidence |
|---|---|---|---|
| 1 | v1.0.1 password hashes work after import | Pass | 14 of 14 passwords sign in, every wrong one is refused |
| 2 | Memory and startup within 8 GB | Pass, local Docker only | Peaks add up to 1.1 GB, Keycloak 621 MiB of its 2 GB |
| 3 | Username-only user, forced password change | Pass | Only username and password fields were ever shown |
| 4 | `/auth` behind Caddy, localhost, client IP | Pass | Real address logged, spoofed one ignored |
| 5 | Per-IP limit in Caddy | Pass | Attempt 21 within a minute gets 429 |
| 6 | Slow request through `proxy.ts` | Pass | 120 s request succeeds with `proxyTimeout` set |

## Test setup

Docker Desktop on Windows 11 (WSL 2, Linux 6.18, Docker 29.10.1, 12 CPUs,
15.6 GB for the Docker VM). **This is a constrained local setup, not a real
host.**

- `web`, the migrations and the password hashing code come from the `v1.0.1`
  tag. The auth code on `main` is identical.
- The API is a stand-in: FastAPI and Authlib run the code flow from ADR
  section 4 (confidential client, PKCE S256, opaque cookie), with
  SQLAlchemy and psycopg loaded but unused.
- Test clients are containers with fixed addresses on the Compose network.
  Sign-ins marked "Chromium" use a real browser that fills in Keycloak's form.
- Caddy used its internal certificate authority, not Let's Encrypt.

## 1. Password hashes

`hashPassword` from v1.0.1 made the hashes. A service account holding only
`manage-users` and `view-events` imported them through the admin API in the
ADR's credential format. Then Chromium signed in through the login form.

| Password | Length |
|---|---|
| ASCII, shortest allowed, HTML and shell symbols | 16, 8, 22 characters |
| Leading and trailing spaces | 24 characters |
| Umlauts, composed (NFC) and decomposed (NFD) | 12, 13 characters |
| Bengali, Chinese and Japanese characters, emoji | 15, 12, 14 characters |
| Longest allowed: ASCII, 2-byte, 3-byte, emoji | 128 characters each, up to 384 bytes |
| Hash read from the `accounts` row that v1.0.1 `create-admin` wrote | 19 characters |

- All 14 sign in. A wrong password is refused for all 14 with "Invalid
  username or password." Near misses are refused too: spaces trimmed, one
  character short, last character changed, and NFC typed for NFD.
- Keycloak keeps the imported hash at sign-in. It does not re-hash, because
  its argon2 options are set to our parameters.
- A hash without base64 padding is refused, so the ADR's warning is right.
- A disabled user stays blocked, and a pending password change becomes the
  required action.

**Lockout got in the way at first.** In one run six right passwords were
refused. Keycloak's event log gave the reason `user_temporarily_disabled`: by
default two failures within one second lock the user for 60 seconds. With that
check off (change 1 below) the complete run passed.

## 2. Memory and startup

**Method.** Every container has a memory limit and no swap: Keycloak 2 GB,
Postgres 1.5 GB, `web` 1 GB, API 1 GB, Caddy 256 MB. That is 5.75 GB, which
leaves 2.25 GB of an 8 GB host for the system. All five share two CPU cores.
"Idle" and "burst" are `docker stats` values, without inactive page cache.
"Peak" is the kernel's `memory.peak` over the whole run, including page cache.
The test client runs outside the limits.

| MiB | Idle, 2 min after start | Highest in burst | Peak, whole run |
|---|---|---|---|
| Keycloak | 487 | 597 | 621 |
| Postgres (both databases) | 39 | 140 | 184 |
| API stand-in | 71 | 120 | 167 |
| `web` | 58 | 60 | 71 |
| Caddy | 12 | 36 | 70 |
| **Total** | **667** | **953** | **1,113** |

No container was killed for memory. Peaks did not happen at the same moment,
so the last total is an upper bound.

**Startup**, with images already built, from `up` to healthy:

| | Postgres | `web` | Keycloak |
|---|---|---|---|
| First start, empty volume | 10 s | 16 s | 36 s |
| Second start | 6 s | 12 s | 13 s |

**Sign-ins** (login page, password, callback, token exchange). None failed.

| At the same time | Sign-ins | Per second | Whole flow, median | 95th percentile |
|---|---|---|---|---|
| 1 | 50 | 10.2 | 82 ms | 128 ms |
| 10 | 200 | 20.5 | 475 ms | 651 ms |
| 25 | 200 | 23.5 | 1.0 s | 1.3 s |
| 50 | 200 | 25.4 | 1.9 s | 2.2 s |
| 25, sustained for 148 s | 4,000 | 27.0 | 0.9 s | 1.3 s |

Two cores give about 25 sign-ins per second. CPU is the limit, not memory.

**Not measured:** a real 8 GB host, the memory of the operating system and
Docker, building images on the host while the stack runs, the finished API,
large HR data sets, backups, and memory over days. These cores are probably
faster than those of a small cloud server.

## 3. Username-only user

The admin API created a user with a username and a temporary password and
nothing else. In Chromium:

- The temporary password led to "Update password". No app session existed at
  that point, and leaving the page did not create one.
- Refused as new password: 7 characters, 129 characters, the username, two
  different entries.
- After the change the user was signed in. The temporary password no longer
  worked.
- The only visible fields on any page were username, password, new password,
  confirmation and the "sign out from other devices" box.
- Keycloak stores no email or name, and the ID token contains none. It does
  contain `email_verified: false`.

## 4. `/auth`, localhost and client IP

- **Behind Caddy:** sign-in works at `https://<domain>/auth`. The browser
  contacted one origin only. The API used Keycloak's internal address for
  discovery and tokens, and the public issuer matched.
- **Localhost without Caddy:** sign-in works in Chromium with Keycloak on
  `http://localhost:18080/auth` and the API on `http://localhost:18000`.
- **Client IP:** Keycloak logged the right address for two different clients.
  With a spoofed `X-Forwarded-For` it still logged the real one, for both
  successful and failed sign-ins.
- **The API** got exactly one `X-Forwarded-For` entry, the real address, both
  directly behind Caddy and through a Next.js rewrite.
- **Inside the Docker network:** Keycloak ignored `X-Forwarded-For` from a
  container other than Caddy.
- **Closed paths:** the admin console, admin API, `master` realm, health and
  metrics cannot be reached through Caddy. 16 paths were tried, including
  `..`, `%2e%2e`, `%2f` and `..;` tricks.

**Not tested:** clients from the internet, IPv6, a CDN in front of Caddy. The
clients were containers. Docker Desktop hides the address of clients that
come in through a published port, so that part needs a Linux host.

## 5. Per-IP limit in Caddy

The image builds from `caddy:2.11.9-builder-alpine` with `caddy-ratelimit` at
commit `5625512f24f6f59d6f64fb3aafe5eecff0b286db`. `caddy list-modules`
confirms the version.

With a limit of 20 per minute, 20 attempts reached Keycloak and the next 5 got
429. Each attempt used a different username, so Keycloak's lockout played no
part, and a different spoofed `X-Forwarded-For`, which did not help. A second
address could still sign in. Other pages kept loading for the limited address.

**The limit counts all attempts, not only failures**, so a right password is
refused as well once the limit is reached. An office behind one public address
shares one allowance. Twenty was a test value.

Keycloak's lockout per user was checked separately: 19 fast failures do not
lock, 20 do, and the user can sign in again after 30 seconds.

## 6. Slow requests through `proxy.ts`

A minimal app on Next.js 16.4.6, the version in `web`, rewrites to the API
stand-in in `proxy.ts`.

| Setting | Request | Result |
|---|---|---|
| Default | 20 s | 200 |
| Default | 40 s | 500 after 30 s |
| `experimental.proxyTimeout: 125_000` | 40 s and 120 s | 200 |
| Same, through Caddy | 120 s | 200 |
| Same | 135 s | 500 after 125 s |

Uploads of 5 and 9 MB arrive whole. **A 12 MB upload hangs until the timeout
and then fails with 500**, because Next.js passes on only the first 10 MB
(`experimental.proxyClientMaxBodySize`). Imports are limited to 5 MB today, so
this matters only if that limit is raised.

The real `web` app was not changed or tested with a rewrite.

## Images and packages checked

Images are pinned by digest, npm and PyPI packages by exact version.

| What | Checked |
|---|---|
| `quay.io/keycloak/keycloak:26.8.4` | The address Keycloak's docs give. Matches release 26.8.4 on GitHub (2026-12-21). |
| `caddy:2.11.9-alpine`, `-builder-alpine` | Docker official images. Matches Caddy's GitHub release. |
| `mholt/caddy-ratelimit` | Owned by Caddy's author, not a fork, not archived, 527 stars. The pinned commit is the newest and has a verified signature. |
| `postgres:16-alpine`, `python:3.14.11-slim`, `node:26-alpine` | Docker official images |
| `mcr.microsoft.com/playwright:v1.65.2-noble` | Microsoft's registry, same version as `web` |
| FastAPI, Uvicorn, Authlib, HTTPX, ItsDangerous, SQLAlchemy, psycopg | Exact names on PyPI, linking to the projects' own repositories |
| `next`, `react`, `playwright`, `tsx`, `@node-rs/argon2`, `server-only` | Already used by `web` at these versions (`playwright` through `@playwright/test`) |

Image signatures were not verified.

## Changes ADR-0013 needs

**Security settings the ADR does not mention**

1. **Lockout (section 4).** Set `quickLoginCheckMilliSeconds: 0`, otherwise two
   fast failures lock a user for 60 seconds. Set `bruteForceStrategy: LINEAR`,
   so the wait grows by 30 seconds with every failure from the 20th on. By
   default it grows only once per 20 failures. Today it doubles each time,
   which Keycloak does not offer.
2. **Direct password grants (section 4).** Turning them off for our client is
   not enough. Every new realm has a public client `admin-cli` that allows
   them, and its token endpoint is under the public `/auth/realms/hr/*`. A
   password check through Caddy worked that way with default settings. The
   `setup` job must disable `admin-cli`, `account`, `account-console` and
   `security-admin-console` in our realm.
3. **Per-IP limit (section 4).** Cover the token endpoint as well as the login
   form. State that it counts all attempts, and choose the number with offices
   behind one address in mind.
4. **Trusted proxy (sections 2 and 9).** Set `KC_PROXY_HEADERS=xforwarded` and
   `KC_PROXY_TRUSTED_ADDRESSES` to Caddy's address. Caddy then needs a fixed
   address in Compose. Operators with their own proxy must set theirs.

**Needed to make it work**

5. **Service accounts (section 4).** Roles alone are not enough. Keycloak 26.8
   answers 401 unless the client also has the `kc-admin-api` client scope.
   "Full scope allowed" is deprecated and should be off, with the roles mapped
   to the client.
6. **Internal and public address (section 4).** Set `KC_HOSTNAME` to the public
   URL and `KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true`, and give Authlib the public
   issuer. Otherwise it rejects the discovery document.
7. **Rewrite (sections 2 and 7).** Set `experimental.proxyTimeout` a little
   above 120 s. It is fixed at build time and still experimental. Note the
   10 MB limit for uploads.

**Numbers and wording**

8. **Section 5.** The import is proven. The fallback is not needed.
9. **Section 9.** Add the measured memory. Set `KC_CACHE=local`, because by
   default a single Keycloak starts clustering and opens port 7800.
10. **8 GB minimum.** The stack used far less here. The decision can stay, since
    host builds and the finished API are not measured yet. Repeat the
    measurement on a real 8 GB host before the release.
