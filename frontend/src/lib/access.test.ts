import { describe, expect, it } from "vitest";

import type { Permissions } from "../api/types";
import { addDepartment, describeAccess, toggle, withEmployee } from "./access";

const brief = (id: string) => ({ id, name: id, email: `${id}@example.com`, department: null });

describe("toggle", () => {
  it("adds and removes", () => {
    expect(toggle(["a"], "b")).toEqual(["a", "b"]);
    expect(toggle(["a", "b"], "a")).toEqual(["b"]);
  });
});

describe("addDepartment", () => {
  it("trims and ignores case-insensitive duplicates", () => {
    expect(addDepartment(["HR"], "  hr ")).toEqual(["HR"]);
    expect(addDepartment(["HR"], "Finance  Ops")).toEqual(["HR", "Finance Ops"]);
    expect(addDepartment(["HR"], "   ")).toEqual(["HR"]);
  });
});

describe("describeAccess", () => {
  it("describes each state", () => {
    expect(describeAccess({ visibility: "company", granted_users: 0, granted_departments: 0 })).toBe("Whole company");
    expect(describeAccess({ visibility: "restricted", granted_users: 0, granted_departments: 0 })).toBe("Admins only");
    expect(describeAccess({ visibility: "restricted", granted_users: 1, granted_departments: 2 })).toBe("1 person + 2 departments");
  });
});

describe("withEmployee", () => {
  const current: Permissions = { document_id: "d", visibility: "restricted", users: [brief("u1"), brief("u2")], departments: ["HR"] };

  it("adds one employee and keeps everyone else", () => {
    expect(withEmployee(current, "u3", true)).toEqual({ visibility: "restricted", user_ids: ["u1", "u2", "u3"], departments: ["HR"] });
  });

  it("is idempotent when granting twice", () => {
    expect(withEmployee(current, "u1", true).user_ids).toEqual(["u2", "u1"]);
  });

  it("removes one employee only", () => {
    expect(withEmployee(current, "u1", false).user_ids).toEqual(["u2"]);
  });
});
