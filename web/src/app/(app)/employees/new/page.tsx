import type { Metadata } from "next";

import { Role, requireRole } from "@/auth";
import { PageHeader } from "@/components/common/page-header";
import { Card, CardContent } from "@/components/ui/card";
import type { EmployeeFormOptions } from "@/contracts";
import { callApi } from "@/server/api";
import { getEmployeeFormOptions } from "@/generated/api";

import { EmployeeForm } from "../_components/employee-form";

export const metadata: Metadata = { title: "Add employee" };

export default async function NewEmployeePage() {
  await requireRole(Role.HR_ADMIN, { onFail: "redirect" });
  const options = await callApi<EmployeeFormOptions>((client) =>
    getEmployeeFormOptions({ client }),
  );

  return (
    <>
      <PageHeader
        title="Add employee"
        description="Creates the employee record and a login account. The employee ID is assigned automatically."
        breadcrumbs={[
          { label: "Employees", href: "/employees" },
          { label: "Add employee" },
        ]}
      />
      <Card>
        <CardContent>
          <EmployeeForm mode="create" options={options} />
        </CardContent>
      </Card>
    </>
  );
}
