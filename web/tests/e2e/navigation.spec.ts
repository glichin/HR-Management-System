import { expect, test } from "../support/fixtures";

const HR_NAV = [
  "Dashboard",
  "Manage employees",
  "Add employee",
  "Departments",
  "Positions",
  "Import and export",
  "Manage notices",
  "Pending requests",
  "All leave",
  "Apply for leave",
  "My leave",
  "Manage appraisals",
  "Add appraisal",
  "AI assistant access",
  "Audit log",
];
const EMPLOYEE_NAV = ["Dashboard", "Apply for leave", "Leave history"];

test.describe("Navigation by role", () => {
  test("HR admin sees the HR navigation", async ({ hr }) => {
    await hr.page.goto("/dashboard");
    expect(await hr.shell.navLabels()).toEqual(HR_NAV);
  });

  test("employee sees only the employee navigation", async ({ employee }) => {
    await employee.page.goto("/dashboard");
    expect(await employee.shell.navLabels()).toEqual(EMPLOYEE_NAV);
  });

  test("user menu offers Profile, Change password and Sign out", async ({
    employee,
  }) => {
    await employee.page.goto("/dashboard");
    const items = await employee.shell.userMenuItems();
    for (const item of ["Profile", "Change password", "Sign out"]) {
      expect(items).toContain(item);
    }
  });

  test("the current page is marked in the navigation", async ({ hr }) => {
    await hr.page.goto("/dashboard");
    await hr.shell.go("Departments");
    await expect(hr.shell.navLink("Departments")).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expect(hr.shell.navLink("Dashboard")).not.toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("every HR navigation link opens a page with a heading", async ({
    hr,
  }) => {
    await hr.page.goto("/dashboard");
    for (const label of HR_NAV) {
      await hr.shell.go(label);
      await expect(
        hr.page.getByRole("heading", { level: 1 }),
        `${label} page`,
      ).toBeVisible();
    }
  });

  test("every employee navigation link opens a page with a heading", async ({
    employee,
  }) => {
    await employee.page.goto("/dashboard");
    for (const label of EMPLOYEE_NAV) {
      await employee.shell.go(label);
      await expect(
        employee.page.getByRole("heading", { level: 1 }),
        `${label} page`,
      ).toBeVisible();
    }
  });
});

test.describe("Navigation guards", () => {
  test("`/` sends signed-in users to the dashboard and anonymous users to /login", async ({
    hr,
    app,
  }) => {
    await hr.page.goto("/");
    await expect(hr.page).toHaveURL("/dashboard");
    await app.page.goto("/");
    await app.login.expectOnPage();
  });
});
