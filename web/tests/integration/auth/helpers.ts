import { createHash, randomBytes, randomUUID } from "node:crypto";
import { prisma } from "@/auth/db";
import { SESSION_COOKIE } from "@/auth/paths";

export { prisma };

export async function resetDb(): Promise<void> {
  await prisma.$executeRawUnsafe(
    'TRUNCATE "app_sessions", "identity_jobs", "users", "leave_requests", "appraisals", "audit_logs", "employees" RESTART IDENTITY CASCADE',
  );
}

export async function createEmployee(
  overrides: {
    firstName?: string;
    lastName?: string;
    terminated?: boolean;
  } = {},
): Promise<number> {
  const e = await prisma.employee.create({
    data: {
      firstName: overrides.firstName ?? "Jane",
      lastName: overrides.lastName ?? "Doe",
      ...(overrides.terminated
        ? { employmentStatus: "TERMINATED", terminatedAt: new Date() }
        : {}),
    },
  });
  return e.id;
}

export async function createUser(opts: {
  username: string;
  role?: "HR_ADMIN" | "EMPLOYEE";
  employeeId?: number | null;
  mustChangePassword?: boolean;
  disabled?: boolean;
}): Promise<string> {
  const id = randomUUID();
  await prisma.user.create({
    data: {
      id,
      name: opts.username,
      username: opts.username,
      email: `${opts.username}@users.invalid`,
      emailIsPlaceholder: true,
      role: opts.role ?? "EMPLOYEE",
      employeeId: opts.employeeId ?? null,
      mustChangePassword: opts.mustChangePassword ?? false,
      disabledAt: opts.disabled ? new Date() : null,
    },
  });
  return id;
}

/** A session as the API stores it. Returns the browser's request headers. */
export async function startSession(
  userId: string,
  createdAt = new Date(),
): Promise<Headers> {
  const token = randomBytes(32).toString("base64url");
  await prisma.appSession.create({
    data: {
      tokenHash: createHash("sha256").update(token).digest("hex"),
      userId,
      keycloakSessionId: randomUUID(),
      idToken: "sealed",
      createdAt,
      expiresAt: new Date(createdAt.getTime() + 7 * 24 * 60 * 60 * 1000),
    },
  });
  return new Headers({ cookie: `theme=dark; ${SESSION_COOKIE}=${token}` });
}
