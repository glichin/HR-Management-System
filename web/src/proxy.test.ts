import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { config, proxy } from "./proxy";

const SESSION = "__Host-hr_session=abc";

function req(path: string, opts: { cookie?: string; method?: string } = {}) {
  return new NextRequest(`http://localhost:3000${path}`, {
    method: opts.method ?? "GET",
    headers: opts.cookie ? { cookie: opts.cookie } : {},
  });
}

function location(res: Response): string | null {
  const l = res.headers.get("location");
  return l ? new URL(l).pathname + new URL(l).search : null;
}

afterEach(() => vi.unstubAllEnvs());

describe("proxy", () => {
  it("sends anonymous page requests to /login with a callbackUrl", () => {
    expect(location(proxy(req("/employees?page=2")))).toBe(
      "/login?callbackUrl=%2Femployees%3Fpage%3D2",
    );
  });

  it("lets the login page and API routes through without a session", () => {
    for (const p of ["/login", "/api/health", "/api/anything"]) {
      expect(location(proxy(req(p)))).toBeNull();
    }
  });

  it("sends the sign-in routes to the API, with query and headers", () => {
    vi.stubEnv("API_INTERNAL_URL", "http://api:8000");
    for (const [path, method] of [
      ["/api/auth/login?returnTo=%2Femployees", "GET"],
      ["/api/auth/callback?state=a&code=b", "GET"],
      ["/api/auth/change-password", "GET"],
      ["/api/auth/logout", "POST"],
      ["/api/auth/me", "GET"],
    ] as const) {
      const res = proxy(req(path, { method }));
      expect(res.headers.get("x-middleware-rewrite")).toBe(
        `http://api:8000${path}`,
      );
      // No header is replaced, so Origin and X-Forwarded-For arrive unchanged.
      expect(res.headers.get("x-middleware-override-headers")).toBeNull();
    }
  });

  it("never sends anything else under /api/auth to the API", () => {
    vi.stubEnv("API_INTERNAL_URL", "http://api:8000");
    for (const path of [
      "/api/auth/backchannel-logout",
      "/api/auth/backchannel-logout/",
      "/api/auth/backchannel%2Dlogout",
      "/api/auth//backchannel-logout",
      "/api/auth/login/../backchannel-logout",
      "/api/auth/me/backchannel-logout",
      "/api/auth/LOGIN",
      "/api/departments",
    ]) {
      const res = proxy(req(path, { method: "POST" }));
      expect(res.headers.get("x-middleware-rewrite"), path).toBeNull();
    }
  });

  it("does not redirect non-GET requests (server actions enforce auth themselves)", () => {
    expect(location(proxy(req("/employees", { method: "POST" })))).toBeNull();
  });

  it("lets signed-in users through", () => {
    expect(location(proxy(req("/dashboard", { cookie: SESSION })))).toBeNull();
  });

  it("overwrites a client-supplied x-hr-pathname", () => {
    const r = new NextRequest("http://localhost:3000/dashboard", {
      headers: { cookie: SESSION, "x-hr-pathname": "/evil" },
    });
    const res = proxy(r);
    expect(res.headers.get("x-middleware-request-x-hr-pathname")).toBe(
      "/dashboard",
    );
  });

  it("adds a fresh nonce CSP to the response and forwards it (and x-nonce) to Next", () => {
    const r = new NextRequest("http://localhost:3000/dashboard", {
      headers: {
        cookie: SESSION,
        "x-nonce": "attacker",
        "content-security-policy": "script-src *",
      },
    });
    const res = proxy(r);
    const csp = res.headers.get("content-security-policy")!;
    const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
    expect(nonce).toBeTruthy();
    expect(nonce).not.toBe("attacker");
    expect(res.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    expect(
      res.headers.get("x-middleware-request-content-security-policy"),
    ).toBe(csp);
    expect(res.headers.get("x-content-type-options")).toBe("nosniff");
    expect(res.headers.get("cross-origin-opener-policy")).toBe("same-origin");

    const other = proxy(req("/dashboard", { cookie: SESSION }));
    expect(other.headers.get("content-security-policy")).not.toBe(csp);
  });

  it("puts the security headers on redirects too", () => {
    const res = proxy(req("/employees"));
    expect(res.headers.get("location")).toBeTruthy();
    expect(res.headers.get("content-security-policy")).toContain(
      "frame-ancestors 'none'",
    );
    expect(res.headers.get("referrer-policy")).toBe(
      "strict-origin-when-cross-origin",
    );
  });

  it("runs on dotted dynamic routes but skips static assets", () => {
    const matches = (url: string) =>
      unstable_doesMiddlewareMatch({ config, url });
    for (const url of [
      "/",
      "/employees/1.x",
      "/employees/1.json",
      "/notices/report.pdf",
      "/favicon.icon",
    ])
      expect(matches(url), url).toBe(true);
    for (const url of [
      "/_next/static/chunks/app.js",
      "/_next/image?url=%2Fimages%2Fa.png&w=64&q=75",
      "/favicon.ico",
      "/images/logo.png",
      "/fonts/inter.woff2",
    ])
      expect(matches(url), url).toBe(false);
  });
});
