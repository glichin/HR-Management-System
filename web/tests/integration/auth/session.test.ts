import { beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => ({ headers: new Headers() }));
vi.mock("next/headers", () => ({ headers: async () => request.headers }));
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  redirect: (url: string) => {
    throw Object.assign(new Error(`REDIRECT ${url}`), { redirectTo: url });
  },
}));

import { accountAdmin, requireRole, requireSession, Role } from "@/auth";
import { SESSION_COOKIE } from "@/auth/paths";
import {
  createEmployee,
  createUser,
  prisma,
  resetDb,
  startSession,
} from "./helpers";

beforeEach(async () => {
  await resetDb();
  request.headers = new Headers();
});

const UNAUTHENTICATED = { name: "AuthError", code: "UNAUTHENTICATED" };

describe("requireSession / requireRole", () => {
  it("anonymous: UNAUTHENTICATED (throw) or /login?callbackUrl (redirect)", async () => {
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
    await expect(requireRole(Role.HR_ADMIN)).rejects.toMatchObject(
      UNAUTHENTICATED,
    );
    request.headers = new Headers({ "x-hr-pathname": "/employees?page=2" });
    await expect(requireSession({ onFail: "redirect" })).rejects.toMatchObject({
      redirectTo: "/login?callbackUrl=%2Femployees%3Fpage%3D2",
    });
  });

  it("role comes from the user row on every request", async () => {
    const employeeId = await createEmployee({
      firstName: "Hana",
      lastName: "Rahman",
    });
    const hrId = await createUser({
      username: "hradmin",
      role: "HR_ADMIN",
      employeeId,
    });
    request.headers = await startSession(
      await createUser({ username: "emp", mustChangePassword: true }),
    );
    await expect(requireRole(Role.HR_ADMIN)).rejects.toMatchObject({
      code: "FORBIDDEN",
    });
    await expect(
      requireRole(Role.HR_ADMIN, { onFail: "redirect" }),
    ).rejects.toMatchObject({ redirectTo: "/forbidden" });
    await expect(
      requireRole([Role.EMPLOYEE, Role.HR_ADMIN]),
    ).resolves.toMatchObject({ user: { role: "EMPLOYEE" } });

    request.headers = await startSession(hrId);
    expect((await requireRole(Role.HR_ADMIN)).user).toEqual({
      userId: hrId,
      username: "hradmin",
      role: "HR_ADMIN",
      employeeId,
      displayName: "Hana Rahman",
    });
    await prisma.user.update({
      where: { id: hrId },
      data: { role: "EMPLOYEE" },
    });
    await expect(requireRole(Role.HR_ADMIN)).rejects.toMatchObject({
      code: "FORBIDDEN",
    });
  });
});

describe("which sessions count", () => {
  async function signedIn() {
    const employeeId = await createEmployee();
    const userId = await createUser({ username: "emp", employeeId });
    request.headers = await startSession(userId);
    await expect(requireSession()).resolves.toMatchObject({ user: { userId } });
    return { userId, employeeId };
  }

  it("not an unknown token, nor the stored hash", async () => {
    const { userId } = await signedIn();
    const { tokenHash } = await prisma.appSession.findFirstOrThrow({
      where: { userId },
    });
    for (const token of ["unknown", tokenHash, ""]) {
      request.headers = new Headers({ cookie: `${SESSION_COOKIE}=${token}` });
      await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
    }
  });

  it("not an expired one", async () => {
    const { userId } = await signedIn();
    const day = 24 * 60 * 60 * 1000;
    request.headers = await startSession(
      userId,
      new Date(Date.now() - 7 * day - 1000),
    );
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
    request.headers = await startSession(
      userId,
      new Date(Date.now() - 7 * day + 60_000),
    );
    await expect(requireSession()).resolves.toBeTruthy();
  });

  it("not one that was deleted", async () => {
    const { userId } = await signedIn();
    await prisma.appSession.deleteMany({ where: { userId } });
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
  });

  it("not with a pending login, until it is active again", async () => {
    const { userId } = await signedIn();
    const setState = (loginState: "PENDING" | "ACTIVE") =>
      prisma.user.update({ where: { id: userId }, data: { loginState } });
    await setState("PENDING");
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
    await setState("ACTIVE");
    await expect(requireSession()).resolves.toBeTruthy();
  });

  it("not with a disabled login", async () => {
    const { userId } = await signedIn();
    await prisma.user.update({
      where: { id: userId },
      data: { disabledAt: new Date() },
    });
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
  });

  it("not of a terminated employee", async () => {
    const { employeeId } = await signedIn();
    await prisma.employee.update({
      where: { id: employeeId },
      data: { employmentStatus: "TERMINATED", terminatedAt: new Date() },
    });
    await expect(requireSession()).rejects.toMatchObject(UNAUTHENTICATED);
  });
});

describe("updateDisplayName", () => {
  it("renames the user (not the username), joins the caller's tx, NOT_FOUND/VALIDATION", async () => {
    const userId = await createUser({ username: "jane" });

    await prisma.$transaction((tx) =>
      accountAdmin.updateDisplayName(tx, null, userId, "  Jane   Smith "),
    );
    expect(
      await prisma.user.findUniqueOrThrow({
        where: { id: userId },
        select: { name: true, username: true },
      }),
    ).toEqual({ name: "Jane Smith", username: "jane" });

    await expect(
      prisma.$transaction(async (tx) => {
        await accountAdmin.updateDisplayName(tx, null, userId, "Rolled Back");
        throw new Error("caller failed later");
      }),
    ).rejects.toThrow("caller failed later");
    expect(
      (await prisma.user.findUniqueOrThrow({ where: { id: userId } })).name,
    ).toBe("Jane Smith");

    await expect(
      prisma.$transaction((tx) =>
        accountAdmin.updateDisplayName(tx, null, "no-such-user", "X"),
      ),
    ).rejects.toMatchObject({ name: "ServiceError", code: "NOT_FOUND" });
    await expect(
      prisma.$transaction((tx) =>
        accountAdmin.updateDisplayName(tx, null, userId, "   "),
      ),
    ).rejects.toMatchObject({ code: "VALIDATION" });
  });
});
