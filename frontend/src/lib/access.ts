import type { Permissions, Visibility } from "../api/types";

export function toggle(list: string[], item: string): string[] {
  return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
}

/** Case-insensitive de-duplication: "HR" and "hr" are the same department on the server. */
export function addDepartment(list: string[], value: string): string[] {
  const cleaned = value.replace(/\s+/g, " ").trim();
  if (!cleaned) return list;
  return list.some((d) => d.toLowerCase() === cleaned.toLowerCase()) ? list : [...list, cleaned];
}

/** "Whole company", "Admins only", "3 people + 1 department" ... for the documents table. */
export function describeAccess(doc: { visibility: Visibility; granted_users: number; granted_departments: number }): string {
  if (doc.visibility === "company") return "Whole company";
  const parts: string[] = [];
  if (doc.granted_users) parts.push(`${doc.granted_users} ${doc.granted_users === 1 ? "person" : "people"}`);
  if (doc.granted_departments) parts.push(`${doc.granted_departments} ${doc.granted_departments === 1 ? "department" : "departments"}`);
  return parts.length ? parts.join(" + ") : "Admins only";
}

/**
 * The complete access list to send after granting or withdrawing ONE employee's direct access to a document.
 * The server replaces the whole list, so everything else in `current` is carried over unchanged.
 */
export function withEmployee(
  current: Permissions,
  employeeId: string,
  allowed: boolean,
): { visibility: Visibility; user_ids: string[]; departments: string[] } {
  const ids = current.users.map((u) => u.id).filter((id) => id !== employeeId);
  if (allowed) ids.push(employeeId);
  return { visibility: "restricted", user_ids: ids, departments: current.departments };
}
