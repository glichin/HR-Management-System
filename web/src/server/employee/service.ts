import "server-only";

import { Role } from "@/contracts/auth";
import type {
  EmployeeDetail,
  EmployeeListItem,
  EmployeeService,
} from "@/contracts/employee";
import type { Prisma } from "@/generated/prisma/client";
import { toIsoDateOrNull, toIsoInstant, toIsoInstantOrNull } from "@/lib/dates";
import { entityIdSchema } from "@/lib/validation/common";
import { listEmployeesFilterSchema } from "@/lib/validation/employee";
import { db } from "../db";
import { notFoundError } from "../errors";
import { assertRole, fullName } from "../shared";

// The reads behind the MCP tools. The screens use the Python API, which also has
// all writes (api/hr_api/employees). These go when MCP moves there.

export const MESSAGES = {
  notFound: "Employee not found.",
  noProfile: "Your account is not linked to an employee record.",
} as const;

const detailSelect = {
  id: true,
  firstName: true,
  middleName: true,
  lastName: true,
  email: true,
  contactNo: true,
  country: true,
  homeTown: true,
  gender: true,
  maritalStatus: true,
  dateOfBirth: true,
  employmentType: true,
  hireDate: true,
  employeeNumber: true,
  employmentStatus: true,
  terminatedAt: true,
  createdAt: true,
  department: { select: { id: true, name: true } },
  position: { select: { id: true, name: true } },
  user: { select: { username: true, emailIsPlaceholder: true } },
} as const satisfies Prisma.EmployeeSelect;

type DetailRow = Prisma.EmployeeGetPayload<{ select: typeof detailSelect }>;

function toDetail(r: DetailRow): EmployeeDetail {
  return {
    id: r.id,
    firstName: r.firstName,
    middleName: r.middleName,
    lastName: r.lastName,
    fullName: fullName(r),
    department: r.department
      ? { id: r.department.id, label: r.department.name }
      : null,
    position: r.position ? { id: r.position.id, label: r.position.name } : null,
    employmentType: r.employmentType,
    hireDate: toIsoDateOrNull(r.hireDate),
    employeeNumber: r.employeeNumber,
    country: r.country,
    homeTown: r.homeTown,
    contactNo: r.contactNo,
    email: r.email,
    emailIsPlaceholder: r.user?.emailIsPlaceholder ?? false,
    gender: r.gender,
    maritalStatus: r.maritalStatus,
    dateOfBirth: toIsoDateOrNull(r.dateOfBirth),
    username: r.user?.username ?? null,
    status: r.employmentStatus,
    terminatedAt: toIsoInstantOrNull(r.terminatedAt),
    createdAt: toIsoInstant(r.createdAt),
  };
}

async function findVisibleDetail(id: number): Promise<DetailRow> {
  const row = await db.employee.findFirst({
    where: { id },
    select: detailSelect,
  });
  if (!row) throw notFoundError(MESSAGES.notFound);
  return row;
}

export const employeeService: EmployeeService = {
  async listEmployees(actor, filter) {
    assertRole(actor, Role.HR_ADMIN);
    const { status } = listEmployeesFilterSchema.parse(filter ?? {});
    const rows = await db.employee.findMany({
      where: {
        ...(status === "ALL" ? {} : { employmentStatus: status }),
      },
      select: {
        id: true,
        firstName: true,
        middleName: true,
        lastName: true,
        email: true,
        employmentStatus: true,
        terminatedAt: true,
        department: { select: { name: true } },
        position: { select: { name: true } },
        user: { select: { role: true } },
      },
      orderBy: { id: "asc" },
    });
    return rows.map((r): EmployeeListItem => ({
      id: r.id,
      fullName: fullName(r),
      positionName: r.position?.name ?? null,
      departmentName: r.department?.name ?? null,
      email: r.email,
      role: r.user?.role ?? null,
      status: r.employmentStatus,
      terminatedAt: toIsoInstantOrNull(r.terminatedAt),
    }));
  },

  async getEmployee(actor, rawId) {
    assertRole(actor, Role.HR_ADMIN, Role.EMPLOYEE);
    const id = entityIdSchema.parse(rawId);
    if (actor.role !== Role.HR_ADMIN && id !== actor.employeeId) {
      throw notFoundError(MESSAGES.notFound);
    }
    return toDetail(await findVisibleDetail(id));
  },

  async getMyProfile(actor) {
    assertRole(actor, Role.HR_ADMIN, Role.EMPLOYEE);
    if (actor.employeeId == null) throw notFoundError(MESSAGES.noProfile);
    return toDetail(await findVisibleDetail(actor.employeeId));
  },
};
