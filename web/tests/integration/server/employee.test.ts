import { afterAll, beforeEach, describe, expect, it } from "vitest";
import { employeeService as service } from "@/server/employee/service";
import {
  db,
  makeEmployee,
  makePerson,
  rejection,
  resetDatabase,
} from "./helpers";

beforeEach(resetDatabase);
afterAll(() => db.$disconnect());

async function setup() {
  const hr = await makePerson("HR_ADMIN", {
    firstName: "Hr",
    lastName: "Admin",
  });
  const emp = await makePerson("EMPLOYEE", {
    firstName: "Emp",
    lastName: "One",
  });
  return { hr, emp };
}

it("the database rejects an untrimmed or empty employee number", async () => {
  for (const employeeNumber of ["", " A1", "A1 "]) {
    await expect(makeEmployee({ employeeNumber })).rejects.toThrow();
  }
});

describe("employeeService reads", () => {
  it("lists ACTIVE by default with role; TERMINATED/ALL on request", async () => {
    const { hr } = await setup();
    const gone = await makeEmployee({
      firstName: "Gone",
      lastName: "Away",
      employmentStatus: "TERMINATED",
      terminatedAt: new Date("2026-01-01T00:00:00Z"),
    });

    const active = await service.listEmployees(hr.actor);
    expect(active.map((e) => e.fullName)).toEqual(["Hr Admin", "Emp One"]);
    expect(active.map((e) => e.role)).toEqual(["HR_ADMIN", "EMPLOYEE"]);

    const terminated = await service.listEmployees(hr.actor, {
      status: "TERMINATED",
    });
    expect(terminated).toEqual([
      expect.objectContaining({
        id: gone.id,
        role: null,
        status: "TERMINATED",
        terminatedAt: "2026-01-01T00:00:00.000Z",
      }),
    ]);
    expect(
      await service.listEmployees(hr.actor, { status: "ALL" }),
    ).toHaveLength(3);
  });

  it("an employee sees only their own record; another id is NOT_FOUND (legacy IDOR)", async () => {
    const { hr, emp } = await setup();
    expect((await service.getEmployee(emp.actor, emp.employee.id)).id).toBe(
      emp.employee.id,
    );
    expect(
      (await rejection(service.getEmployee(emp.actor, hr.employee.id))).code,
    ).toBe("NOT_FOUND");
    expect((await service.getMyProfile(emp.actor)).firstName).toBe("Emp");
  });

  it("an account without an employee record has no profile", async () => {
    const { hr } = await setup();
    const e = await rejection(
      service.getMyProfile({ ...hr.actor, employeeId: null }),
    );
    expect(e.code).toBe("NOT_FOUND");
  });

  it("the list is FORBIDDEN for employees", async () => {
    const { emp } = await setup();
    for (const call of [() => service.listEmployees(emp.actor)]) {
      expect((await rejection(call())).code).toBe("FORBIDDEN");
    }
  });
});
