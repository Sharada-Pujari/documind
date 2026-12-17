import type { IconName } from "../components/ui";
import type { Role } from "../api/types";

/** One screen of the app. Every route belongs to exactly one role: the first path segment says which. */
export interface RouteDef {
  path: string;
  label: string;
  icon: IconName;
}

export const ADMIN_ROUTES: RouteDef[] = [
  { path: "/admin/overview", label: "Overview", icon: "overview" },
  { path: "/admin/documents", label: "Documents", icon: "documents" },
  { path: "/admin/employees", label: "Employees", icon: "users" },
  { path: "/admin/analytics", label: "Analytics", icon: "evaluation" },
  { path: "/admin/compare", label: "Compare", icon: "compare" },
  { path: "/admin/evaluation", label: "Evaluation", icon: "check" },
  { path: "/admin/settings", label: "Settings", icon: "settings" },
];

export const EMPLOYEE_ROUTES: RouteDef[] = [
  { path: "/employee/overview", label: "Overview", icon: "overview" },
  { path: "/employee/chat", label: "AI Document Chat", icon: "chat" },
  { path: "/employee/documents", label: "My Documents", icon: "documents" },
  { path: "/employee/history", label: "Chat History", icon: "history" },
  { path: "/employee/profile", label: "Profile", icon: "profile" },
];

export function routesFor(role: Role): RouteDef[] {
  return role === "admin" ? ADMIN_ROUTES : EMPLOYEE_ROUTES;
}

export function homeFor(role: Role): string {
  return routesFor(role)[0].path;
}

export interface ParsedHash {
  path: string;
  params: URLSearchParams;
}

/** `#/employee/chat?c=123` -> `{ path: "/employee/chat", params: { c: "123" } }`. */
export function parseHash(hash: string): ParsedHash {
  const raw = hash.replace(/^#/, "");
  const [pathPart, query = ""] = raw.split("?", 2);
  const path = "/" + pathPart.replace(/^\/+/, "").replace(/\/+$/, "");
  return { path, params: new URLSearchParams(query) };
}

export function hrefFor(path: string, params?: Record<string, string>): string {
  const query = params ? new URLSearchParams(params).toString() : "";
  return `#${path}${query ? `?${query}` : ""}`;
}

export interface Resolved extends ParsedHash {
  /** True when the requested address was not allowed for this role (or did not exist) and was replaced. */
  redirected: boolean;
}

/**
 * Route guard. A role may only open its own screens: an employee asking for `/admin/...` (or anything unknown)
 * lands on their own home page. This is a convenience, not security: the server independently refuses every
 * admin API call from an employee.
 */
export function resolveRoute(hash: string, role: Role): Resolved {
  const parsed = parseHash(hash);
  if (routesFor(role).some((r) => r.path === parsed.path)) return { ...parsed, redirected: false };
  return { path: homeFor(role), params: new URLSearchParams(), redirected: true };
}
