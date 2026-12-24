import { NextResponse } from "next/server";

export function proxy(request) {
  const { pathname, search } = request.nextUrl;
  const path = pathname.replace(/^\/next\//, "/spike/");
  return NextResponse.rewrite(new URL(path + search, process.env.API_ORIGIN));
}

export const config = { matcher: ["/next/:path*"] };
