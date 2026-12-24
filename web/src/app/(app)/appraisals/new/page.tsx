import type { Metadata } from "next";

import { PageHeader } from "@/components/common/page-header";
import { Card, CardContent } from "@/components/ui/card";

import { Role, requireRole } from "@/auth";
import type { EmployeeId, Option } from "@/contracts";
import { callApi } from "@/server/api";
import { listEmployeeOptions } from "@/generated/api";
import { AppraisalForm } from "../appraisal-client";

export const metadata: Metadata = { title: "Add appraisal" };

export default async function NewAppraisalPage() {
  await requireRole(Role.HR_ADMIN, { onFail: "redirect" });
  const employees = await callApi<Option<EmployeeId>[]>((client) =>
    listEmployeeOptions({ client }),
  );

  return (
    <>
      <PageHeader
        title="Add appraisal"
        breadcrumbs={[
          { label: "Appraisals", href: "/appraisals" },
          { label: "Add appraisal" },
        ]}
      />
      <Card className="max-w-3xl">
        <CardContent>
          <AppraisalForm employees={employees} />
        </CardContent>
      </Card>
    </>
  );
}
