"use client";

import { useEffect } from "react";

/**
 * Opens the sign-in page when the app itself navigated to /login. Its router
 * cannot follow a redirect that leaves the app.
 */
export function OpenSignIn({ url }: { url: string }) {
  useEffect(() => {
    window.location.replace(url);
  }, [url]);
  return null;
}
