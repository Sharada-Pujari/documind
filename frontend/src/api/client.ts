import axios, { AxiosError } from "axios";

import type {
  AdminDocument,
  AdminDocumentDetail,
  AdminUploadResult,
  Analytics,
  AuthConfig,
  ChatResponse,
  ChunkOut,
  CompareResponse,
  ConversationDetail,
  ConversationOut,
  Dashboard,
  Employee,
  EmployeeCreateBody,
  EmployeeDashboard,
  EmployeeDetail,
  EmployeeDocument,
  EmployeeList,
  EmployeePatchBody,
  EvaluationRun,
  Health,
  LoginResult,
  Permissions,
  Readiness,
  Role,
  User,
  Visibility,
} from "./types";

// Relative base URL: the Vite dev server (and the production nginx) proxies `/api` to the backend,
// so the browser sees a single origin and no CORS configuration is needed.
export const api = axios.create({ baseURL: "/api", timeout: 30_000 });

// ----------------------------------------------------------------------------- token handling
// The token lives in sessionStorage: it survives a refresh but not closing the tab. localStorage
// would keep it for good, which widens the damage of any XSS. Nothing here is rendered as raw HTML.
const TOKEN_KEY = "documind.token";
let onUnauthorized: (() => void) | null = null;

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}
export function setToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}
export function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

api.interceptors.request.use((config) => {
  const token = getToken();
  if (token) config.headers.set("Authorization", `Bearer ${token}`);
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    // An expired, revoked or invalid token anywhere logs the user out. A failed *login* is a 401 too, but the
    // login form handles that itself (no token is stored yet, so there is nothing to clear).
    if (error.response?.status === 401 && getToken() && onUnauthorized) onUnauthorized();
    return Promise.reject(error);
  },
);

/** A message that is safe and useful to show to a person. */
export function errorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    if (!error.response) return "Cannot reach the backend API. Is it running?";
    const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string };
      if (first?.msg) return first.msg.replace(/^Value error, /, "");
    }
    if (error.response.status === 429) return "Too many requests. Please wait a moment and try again.";
    if (error.response.status === 403) return "You do not have permission to do that.";
    return `The request failed (${error.response.status}).`;
  }
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}

// ----------------------------------------------------------------------------- auth
export async function fetchAuthConfig(): Promise<AuthConfig> {
  return (await api.get<AuthConfig>("/auth/config")).data;
}

/** Public sign-up. It always creates an EMPLOYEE: the request has no role and the server would reject one. */
export async function register(name: string, email: string, password: string): Promise<void> {
  await api.post("/auth/register", { name, email, password });
}

export async function login(email: string, password: string): Promise<LoginResult> {
  const form = new URLSearchParams({ username: email, password });
  const { data } = await api.post<{ access_token: string; role: Role }>("/auth/login", form);
  return { token: data.access_token, role: data.role };
}

export async function fetchMe(): Promise<User> {
  return (await api.get<User>("/auth/me")).data;
}

/** Ends every session of this account on the server (the token is revoked), not just this browser tab. */
export async function logout(): Promise<void> {
  await api.post("/auth/logout");
}

/** Returns a fresh token: changing the password signs out all the other sessions. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<string> {
  const { data } = await api.post<{ access_token: string }>("/auth/change-password", {
    current_password: currentPassword,
    new_password: newPassword,
  });
  return data.access_token;
}

// ----------------------------------------------------------------------------- admin: dashboard and analytics
export async function fetchDashboard(): Promise<Dashboard> {
  return (await api.get<Dashboard>("/admin/dashboard")).data;
}

export async function fetchAnalytics(days: number): Promise<Analytics> {
  return (await api.get<Analytics>("/admin/analytics", { params: { days } })).data;
}

// ----------------------------------------------------------------------------- admin: documents
export interface AdminDocumentFilters {
  q?: string;
  status?: string;
}

export async function adminListDocuments(filters: AdminDocumentFilters = {}): Promise<AdminDocument[]> {
  const params = { limit: 200, q: filters.q || undefined, status: filters.status || undefined };
  return (await api.get<{ items: AdminDocument[] }>("/admin/documents", { params })).data.items;
}

export async function adminGetDocument(id: string): Promise<AdminDocumentDetail> {
  return (await api.get<AdminDocumentDetail>(`/admin/documents/${id}`)).data;
}

export async function adminUploadDocuments(files: File[], visibility: Visibility): Promise<AdminUploadResult[]> {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  form.append("visibility", visibility);
  const { data } = await api.post<{ results: AdminUploadResult[] }>("/admin/documents/upload", form, { timeout: 120_000 });
  return data.results;
}

export async function adminDeleteDocument(id: string): Promise<void> {
  await api.delete(`/admin/documents/${id}`, { timeout: 60_000 });
}

export async function adminReprocessDocument(id: string): Promise<void> {
  await api.post(`/admin/documents/${id}/reprocess`);
}

export async function adminListChunks(id: string): Promise<ChunkOut[]> {
  return (await api.get<{ items: ChunkOut[] }>(`/admin/documents/${id}/chunks`, { params: { limit: 200 } })).data.items;
}

export async function getPermissions(id: string): Promise<Permissions> {
  return (await api.get<Permissions>(`/admin/documents/${id}/permissions`)).data;
}

/** Replaces the COMPLETE access list of a document. */
export async function setPermissions(
  id: string,
  body: { visibility: Visibility; user_ids: string[]; departments: string[] },
): Promise<Permissions> {
  return (await api.post<Permissions>(`/admin/documents/${id}/permissions`, body)).data;
}

// ----------------------------------------------------------------------------- admin: employees
export interface EmployeeFilters {
  q?: string;
  department?: string;
  active?: boolean;
}

export async function listEmployees(filters: EmployeeFilters = {}): Promise<EmployeeList> {
  const params = { limit: 200, q: filters.q || undefined, department: filters.department || undefined, active: filters.active };
  return (await api.get<EmployeeList>("/admin/employees", { params })).data;
}

export async function getEmployee(id: string): Promise<EmployeeDetail> {
  return (await api.get<EmployeeDetail>(`/admin/employees/${id}`)).data;
}

export async function createEmployee(body: EmployeeCreateBody): Promise<Employee> {
  return (await api.post<Employee>("/admin/employees", body)).data;
}

export async function updateEmployee(id: string, body: EmployeePatchBody): Promise<Employee> {
  return (await api.patch<Employee>(`/admin/employees/${id}`, body)).data;
}

// ----------------------------------------------------------------------------- employee
export async function fetchEmployeeDashboard(): Promise<EmployeeDashboard> {
  return (await api.get<EmployeeDashboard>("/employee/dashboard")).data;
}

export async function listMyDocuments(q?: string): Promise<EmployeeDocument[]> {
  return (await api.get<{ items: EmployeeDocument[] }>("/employee/documents", { params: { limit: 200, q: q || undefined } })).data.items;
}

// ----------------------------------------------------------------------------- conversations
export async function listConversations(): Promise<ConversationOut[]> {
  return (await api.get<{ items: ConversationOut[] }>("/employee/conversations", { params: { limit: 200 } })).data.items;
}

export async function createConversation(): Promise<ConversationOut> {
  return (await api.post<ConversationOut>("/conversations", {})).data;
}

export async function getConversation(id: string): Promise<ConversationDetail> {
  return (await api.get<ConversationDetail>(`/employee/conversations/${id}`)).data;
}

export async function renameConversation(id: string, title: string): Promise<ConversationOut> {
  return (await api.patch<ConversationOut>(`/conversations/${id}`, { title })).data;
}

export async function deleteConversation(id: string): Promise<void> {
  await api.delete(`/employee/conversations/${id}`);
}

// ----------------------------------------------------------------------------- stateless answers, comparison
export async function ask(question: string, documentIds: string[] | null): Promise<ChatResponse> {
  // 120 s: a model call can legitimately take a while; the browser should not give up before the server.
  return (await api.post<ChatResponse>("/chat", { question, document_ids: documentIds }, { timeout: 120_000 })).data;
}

export async function compareDocuments(documentIds: string[], topic: string): Promise<CompareResponse> {
  return (await api.post<CompareResponse>("/compare", { document_ids: documentIds, topic }, { timeout: 120_000 })).data;
}

// ----------------------------------------------------------------------------- health
export async function fetchHealth(): Promise<Health> {
  return (await api.get<Health>("/health")).data;
}

/** The backend answers 503 with a valid body when a dependency is down. */
export async function fetchReadiness(): Promise<Readiness> {
  const res = await api.get<Readiness>("/health/ready", { validateStatus: (s) => s === 200 || s === 503 });
  return res.data;
}

// ----------------------------------------------------------------------------- evaluation (administrators)
export async function startEvaluation(includeGeneration: boolean): Promise<EvaluationRun> {
  return (await api.post<EvaluationRun>("/evaluation/runs", { include_generation: includeGeneration })).data;
}

export async function listEvaluations(): Promise<EvaluationRun[]> {
  return (await api.get<{ items: EvaluationRun[] }>("/evaluation/runs")).data.items;
}

export async function getEvaluation(id: string): Promise<EvaluationRun> {
  return (await api.get<EvaluationRun>(`/evaluation/runs/${id}`)).data;
}
