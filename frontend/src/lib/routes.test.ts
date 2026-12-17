import { describe, expect, it } from "vitest";

import { ADMIN_ROUTES, EMPLOYEE_ROUTES, homeFor, hrefFor, parseHash, resolveRoute } from "./routes";

describe("parseHash", () => {
  it("splits path and query", () => {
    const parsed = parseHash("#/employee/chat?c=abc&doc=1");
    expect(parsed.path).toBe("/employee/chat");
    expect(parsed.params.get("c")).toBe("abc");
    expect(parsed.params.get("doc")).toBe("1");
  });

  it("treats an empty hash as the root", () => {
    expect(parseHash("").path).toBe("/");
    expect(parseHash("#").path).toBe("/");
  });

  it("ignores extra slashes", () => {
    expect(parseHash("#//admin/documents/").path).toBe("/admin/documents");
  });
});

describe("hrefFor", () => {
  it("builds links with and without a query", () => {
    expect(hrefFor("/employee/chat")).toBe("#/employee/chat");
    expect(hrefFor("/employee/chat", { c: "x y" })).toBe("#/employee/chat?c=x+y");
  });
});

describe("resolveRoute (role guard)", () => {
  it("each role starts on its own overview", () => {
    expect(homeFor("admin")).toBe("/admin/overview");
    expect(homeFor("employee")).toBe("/employee/overview");
  });

  it("lets a role open its own screens", () => {
    for (const route of ADMIN_ROUTES) expect(resolveRoute(`#${route.path}`, "admin").redirected).toBe(false);
    for (const route of EMPLOYEE_ROUTES) expect(resolveRoute(`#${route.path}`, "employee").redirected).toBe(false);
  });

  it("keeps the query of an allowed screen", () => {
    expect(resolveRoute("#/employee/chat?c=7", "employee").params.get("c")).toBe("7");
  });

  it("sends an employee away from every admin screen", () => {
    for (const route of ADMIN_ROUTES) {
      const resolved = resolveRoute(`#${route.path}`, "employee");
      expect(resolved).toMatchObject({ path: "/employee/overview", redirected: true });
    }
  });

  it("sends an admin away from every employee screen", () => {
    for (const route of EMPLOYEE_ROUTES) {
      expect(resolveRoute(`#${route.path}`, "admin")).toMatchObject({ path: "/admin/overview", redirected: true });
    }
  });

  it("sends unknown addresses home", () => {
    expect(resolveRoute("", "employee")).toMatchObject({ path: "/employee/overview", redirected: true });
    expect(resolveRoute("#/nope", "admin")).toMatchObject({ path: "/admin/overview", redirected: true });
  });

  it("no screen is shared between the roles", () => {
    const admin = new Set(ADMIN_ROUTES.map((r) => r.path));
    expect(EMPLOYEE_ROUTES.some((r) => admin.has(r.path))).toBe(false);
  });
});
