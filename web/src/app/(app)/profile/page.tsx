import { BotIcon, KeyRoundIcon } from "lucide-react";
import type { Metadata } from "next";

import { requireSession } from "@/auth";
import { changePasswordUrl } from "@/auth/paths";
import { NotFoundState } from "@/components/common/not-found-state";
import { PageHeader } from "@/components/common/page-header";
import { EmployeeDetails } from "@/components/employees/employee-details";
import { ButtonLink, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import type { EmployeeDetail } from "@/contracts";
import { callApi } from "@/server/api";
import { getMyProfile } from "@/generated/api";
import { isServiceError } from "@/server/errors";
import { isMcpEnvEnabled } from "@/env";

export const metadata: Metadata = { title: "My profile" };

export default async function ProfilePage() {
  await requireSession({ onFail: "redirect" });
  const profile = await callApi<EmployeeDetail>((client) =>
    getMyProfile({ client }),
  ).catch((e: unknown) => {
    if (isServiceError(e) && e.code === "NOT_FOUND") return null;
    throw e;
  });

  if (!profile) {
    return (
      <NotFoundState
        title="No employee record"
        description="Your account isn't linked to an employee record. Contact HR if this is unexpected."
      />
    );
  }

  return (
    <>
      <PageHeader
        title="My profile"
        description="Contact HR to correct any of these details."
        breadcrumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "My profile" },
        ]}
        actions={
          <>
            {/* Not a Link: it leaves the app for Keycloak's page. */}
            <a
              href={changePasswordUrl("/profile")}
              className={buttonVariants({ variant: "outline" })}
            >
              <KeyRoundIcon aria-hidden="true" />
              Change password
            </a>
            {isMcpEnvEnabled() && (
              <ButtonLink variant="outline" href="/profile/access-tokens">
                <BotIcon aria-hidden="true" />
                AI assistant access
              </ButtonLink>
            )}
          </>
        }
      />
      <Card>
        <CardContent>
          <EmployeeDetails employee={profile} />
        </CardContent>
      </Card>
    </>
  );
}
