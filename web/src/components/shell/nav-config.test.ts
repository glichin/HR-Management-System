import { describe, expect, it } from "vitest";

import { isActive, navGroupsFor, type NavFeatures } from "./nav-config";

const features: NavFeatures = { mcp: true };

function activeLabels(role: "HR_ADMIN" | "EMPLOYEE", pathname: string) {
  const all = navGroupsFor(role, features).flatMap((g) => g.items);
  return all
    .filter((item) => isActive(item, pathname, all))
    .map((i) => i.label);
}

describe("isActive", () => {
  it.each([
    ["/dashboard", "Dashboard"],
    ["/employees", "Manage employees"],
    ["/employees/42", "Manage employees"],
    ["/employees/42/edit", "Manage employees"],
    ["/employees/new", "Add employee"],
    ["/employees/import", "Import and export"],
    ["/data", "Import and export"],
    ["/org/departments", "Departments"],
    ["/leave/apply", "Apply for leave"],
  ])("HR admin on %s highlights only %s", (pathname, label) => {
    expect(activeLabels("HR_ADMIN", pathname)).toEqual([label]);
  });

  it("matches a non-slash entry only on a path boundary", () => {
    expect(activeLabels("HR_ADMIN", "/employees/importer")).toEqual([
      "Manage employees",
    ]);
  });

  it("highlights nothing for an unknown route", () => {
    expect(activeLabels("HR_ADMIN", "/nowhere")).toEqual([]);
  });

  it("employee on /leave/history highlights Leave history", () => {
    expect(activeLabels("EMPLOYEE", "/leave/history")).toEqual([
      "Leave history",
    ]);
  });
});
