import "server-only";

// Builds a Session user from the users row. Shared by the cookie path
// (session.ts) and the bearer path (access-tokens.ts).

import { Role, type SessionUser } from "@/contracts";
import type { Prisma } from "@/generated/prisma/client";

export function toRole(value: string | null | undefined): Role {
  return value === Role.HR_ADMIN ? Role.HR_ADMIN : Role.EMPLOYEE;
}

/** The user columns a Session is built from (cookie and bearer paths). */
export const sessionUserSelect = {
  id: true,
  username: true,
  name: true,
  role: true,
  employeeId: true,
  loginState: true,
  disabledAt: true,
  employee: {
    select: {
      firstName: true,
      middleName: true,
      lastName: true,
      employmentStatus: true,
    },
  },
} as const satisfies Prisma.UserSelect;

export type SessionUserRow = Prisma.UserGetPayload<{
  select: typeof sessionUserSelect;
}>;

/**
 * Who has no session of any kind. The same checks as find_actor in
 * api/hr_api/auth.py: change both together. users.must_change_password is not
 * checked on either side, because Keycloak enforces the change at sign-in.
 */
export function isLockedOut(user: SessionUserRow): boolean {
  return (
    user.loginState !== "ACTIVE" ||
    user.disabledAt !== null ||
    user.employee?.employmentStatus === "TERMINATED"
  );
}

export function toSessionUser(user: SessionUserRow): SessionUser {
  const fullName = user.employee
    ? [
        user.employee.firstName,
        user.employee.middleName,
        user.employee.lastName,
      ]
        .map((p) => p?.trim())
        .filter(Boolean)
        .join(" ")
    : "";
  return {
    userId: user.id,
    employeeId: user.employeeId,
    username: user.username,
    displayName: fullName || user.name || user.username,
    role: toRole(user.role),
  };
}
