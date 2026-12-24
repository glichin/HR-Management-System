import { CircleAlertIcon } from "lucide-react";
import type { Metadata } from "next";
import { headers } from "next/headers";
import Link from "next/link";
import { redirect } from "next/navigation";

import { getSession } from "@/auth";
import {
  changePasswordUrl,
  DASHBOARD_PATH,
  safeCallbackPath,
  signInUrl,
} from "@/auth/paths";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { cn } from "@/lib/utils";

import { OpenSignIn } from "./open-sign-in";

export const metadata: Metadata = { title: "Sign in" };

/** SignInFailure in api/hr_api/sign_in/routes.py. */
const FAILURES = {
  failed: {
    title: "Sign-in was not completed",
    text: "It may have taken too long. Please try again.",
    retry: "Try again",
  },
  not_allowed: {
    title: "This login can't be used",
    text: "It is not ready yet, or it has been disabled. Please ask your HR administrator.",
    retry: "Use another login",
  },
  unavailable: {
    title: "Sign-in is not available right now",
    text: "Please try again in a few minutes. If it keeps happening, tell your administrator.",
    retry: "Try again",
  },
} as const;

/** For a signed-in user, whom only "Change password" brings here. */
const PASSWORD_UNAVAILABLE = {
  ...FAILURES.unavailable,
  title: "Your password can't be changed right now",
};

function failure(error: string) {
  return Object.hasOwn(FAILURES, error)
    ? FAILURES[error as keyof typeof FAILURES]
    : FAILURES.failed;
}

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { callbackUrl, error } = await searchParams;
  const returnTo = safeCallbackPath(
    typeof callbackUrl === "string" ? callbackUrl : null,
  );
  const signedIn = (await getSession()) !== null;
  if (signedIn && error !== "unavailable") {
    redirect(returnTo ?? DASHBOARD_PATH);
  }

  const url = signedIn ? changePasswordUrl() : signInUrl(returnTo);
  // Never start again by itself after a failure: that could loop.
  const failed = signedIn
    ? PASSWORD_UNAVAILABLE
    : typeof error === "string"
      ? failure(error)
      : null;
  if (!failed && (await headers()).get("sec-fetch-dest") === "document") {
    redirect(url);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">
          <h1>{signedIn ? "Change password" : "Sign in"}</h1>
        </CardTitle>
        {!failed && (
          <CardDescription>Opening the sign-in page…</CardDescription>
        )}
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {failed ? (
          <Alert variant="destructive">
            <CircleAlertIcon aria-hidden="true" />
            <AlertTitle>{failed.title}</AlertTitle>
            <AlertDescription>{failed.text}</AlertDescription>
          </Alert>
        ) : (
          <OpenSignIn url={url} />
        )}
        {/* Plain link: it leaves the app for Keycloak's page. */}
        <a
          href={url}
          className={cn(buttonVariants({ size: "lg" }), "h-10 w-full")}
        >
          {failed ? failed.retry : "Sign in"}
        </a>
        {signedIn && (
          <Link
            href={DASHBOARD_PATH}
            className={cn(
              buttonVariants({ variant: "outline", size: "lg" }),
              "h-10 w-full",
            )}
          >
            Back to the dashboard
          </Link>
        )}
      </CardContent>
    </Card>
  );
}
