import { NextResponse, type NextRequest } from "next/server";
import {
  LOGIN_PATH,
  PUBLIC_API_AUTH_PATHS,
  SESSION_COOKIE,
} from "@/auth/paths";
import {
  buildSecurityHeaders,
  generateNonce,
  NONCE_HEADER,
} from "@/auth/security-headers";
import { env } from "@/env";

function securityHeaders(nonce: string): Record<string, string> {
  const isProduction = env.NODE_ENV === "production";
  const https = env.BETTER_AUTH_URL?.startsWith("https://") ?? false;
  return buildSecurityHeaders({
    nonce,
    isDev: env.NODE_ENV === "development",
    upgradeInsecureRequests: isProduction && https,
    hsts: isProduction && https,
  });
}

function withHeaders(
  response: NextResponse,
  headers: Record<string, string>,
): NextResponse {
  for (const [name, value] of Object.entries(headers)) {
    response.headers.set(name, value);
  }
  return response;
}

/**
 * Sends the request to the Python API, whose addresses are the same as here.
 * All headers go along, so the API sees the browser's Origin, and the client
 * address that Caddy put in X-Forwarded-For.
 */
function toApi(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl;
  return NextResponse.rewrite(new URL(pathname + search, env.API_INTERNAL_URL));
}

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const nonce = generateNonce();
  const headers = securityHeaders(nonce);
  const isPageRequest = request.method === "GET" || request.method === "HEAD";
  const isApi = pathname.startsWith("/api/");

  if (PUBLIC_API_AUTH_PATHS.includes(pathname)) {
    return withHeaders(toApi(request), headers);
  }

  if (
    isPageRequest &&
    !isApi &&
    pathname !== LOGIN_PATH &&
    !request.cookies.has(SESSION_COOKIE)
  ) {
    const url = request.nextUrl.clone();
    url.pathname = LOGIN_PATH;
    url.search = `?callbackUrl=${encodeURIComponent(pathname + search)}`;
    return withHeaders(NextResponse.redirect(url), headers);
  }

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-hr-pathname", pathname + search);
  requestHeaders.set(NONCE_HEADER, nonce);
  requestHeaders.set(
    "Content-Security-Policy",
    headers["Content-Security-Policy"]!,
  );
  return withHeaders(
    NextResponse.next({ request: { headers: requestHeaders } }),
    headers,
  );
}

export const config = {
  matcher: ["/((?!_next/static/|_next/image|favicon\\.ico$|images/|fonts/).*)"],
};
