import { PencilIcon } from "lucide-react";
import type { Metadata } from "next";

import { Role, requireRole } from "@/auth";

import { LoginNotReady } from "@/components/common/login-not-ready";
import { PageHeader } from "@/components/common/page-header";
import { EmploymentStatusBadge } from "@/components/common/status-badges";
import { EmployeeDetails } from "@/components/employees/employee-details";
import { LocalTime } from "@/components/local-time";
import { ButtonLink } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import type { EmployeeRecord } from "@/contracts";
import { callApi } from "@/server/api";
import { getEmployee } from "@/generated/api";
import { idOrNotFound, orNotFound } from "@/server/page";

import {
  LoginActions,
  TerminateEmployeeButton,
} from "../_components/employee-actions";

export const metadata: Metadata = { title: "Employee details" };

export default async function EmployeeDetailPage({
  params,
}: PageProps<"/employees/[id]">) {
  const session = await requireRole(Role.HR_ADMIN, { onFail: "redirect" });
  const id = idOrNotFound((await params).id);
  const employee = await orNotFound(
    callApi<EmployeeRecord>((client) => getEmployee({ client, path: { id } })),
  );

  const name = employee.fullName;
  const active = employee.status === "ACTIVE";

  return (
    <>
      <PageHeader
        title={name}
        description={
          <span className="inline-flex flex-wrap items-center gap-2">
            <EmploymentStatusBadge status={employee.status} />
            {employee.position?.label}
            {employee.department ? ` · ${employee.department.label}` : null}
          </span>
        }
        breadcrumbs={[
          { label: "Employees", href: "/employees" },
          { label: name },
        ]}
        actions={
          active ? (
            <ButtonLink href={`/employees/${employee.id}/edit`}>
              <PencilIcon aria-hidden="true" />
              Edit
            </ButtonLink>
          ) : undefined
        }
      />

      {!active && (
        <p className="mb-6 rounded-lg border bg-muted px-4 py-3 text-sm">
          Terminated on <LocalTime value={employee.terminatedAt} />. Their
          record and history are kept; it can no longer be edited and the login
          is disabled.
        </p>
      )}

      <div className="flex flex-col gap-6">
        <Card>
          <CardContent>
            <EmployeeDetails employee={employee} />
          </CardContent>
        </Card>

        {active && (
          <section
            aria-labelledby="account-actions"
            className="flex flex-col gap-3 rounded-xl border p-4"
          >
            <h2 id="account-actions" className="font-heading font-semibold">
              Account actions
            </h2>
            {employee.loginState === "PENDING" && <LoginNotReady />}
            <div className="flex flex-wrap items-start gap-2">
              <LoginActions
                employeeId={employee.id}
                name={name}
                hasLogin={employee.username !== null}
              />
              {employee.id !== session.user.employeeId && (
                <TerminateEmployeeButton employeeId={employee.id} name={name} />
              )}
            </div>
          </section>
        )}
      </div>
    </>
  );
}
