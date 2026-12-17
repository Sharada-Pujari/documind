import axios, { AxiosError } from "axios";

import type {
  ChatResponse,
  ChunkOut,
  CompareResponse,
  ConversationDetail,
  ConversationOut,
  DocumentOut,
  EvaluationRun,
  Health,
  Readiness,
  UploadResult,
  User,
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
    // An expired or invalid token anywhere logs the user out. A failed *login* is a 401 too, but the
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
    return `The request failed (${error.response.status}).`;
  }
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}

// ----------------------------------------------------------------------------- auth
export async function register(email: string, password: string): Promise<void> {
  await api.post("/auth/register", { email, password });
}

export async function login(email: string, password: string): Promise<string> {
  const form = new URLSearchParams({ username: email, password });
  const { data } = await api.post<{ access_token: string }>("/auth/login", form);
  return data.access_token;
}

export async function fetchMe(): Promise<User> {
  return (await api.get<User>("/auth/me")).data;
}

// ----------------------------------------------------------------------------- documents
export async function listDocuments(): Promise<DocumentOut[]> {
  return (await api.get<{ items: DocumentOut[] }>("/documents", { params: { limit: 200 } })).data.items;
}

export async function uploadDocuments(files: File[]): Promise<UploadResult[]> {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  const { data } = await api.post<{ results: UploadResult[] }>("/documents/upload", form, { timeout: 120_000 });
  return data.results;
}

export async function deleteDocument(id: string): Promise<void> {
  await api.delete(`/documents/${id}`);
}

export async function listChunks(id: string): Promise<ChunkOut[]> {
  return (await api.get<{ items: ChunkOut[] }>(`/documents/${id}/chunks`, { params: { limit: 200 } })).data.items;
}

// ----------------------------------------------------------------------------- conversations
export async function listConversations(): Promise<ConversationOut[]> {
  return (await api.get<{ items: ConversationOut[] }>("/conversations", { params: { limit: 200 } })).data.items;
}

export async function createConversation(): Promise<ConversationOut> {
  return (await api.post<ConversationOut>("/conversations", {})).data;
}

export async function getConversation(id: string): Promise<ConversationDetail> {
  return (await api.get<ConversationDetail>(`/conversations/${id}`)).data;
}

export async function renameConversation(id: string, title: string): Promise<ConversationOut> {
  return (await api.patch<ConversationOut>(`/conversations/${id}`, { title })).data;
}

export async function deleteConversation(id: string): Promise<void> {
  await api.delete(`/conversations/${id}`);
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

// ----------------------------------------------------------------------------- evaluation
export async function startEvaluation(includeGeneration: boolean): Promise<EvaluationRun> {
  return (await api.post<EvaluationRun>("/evaluation/runs", { include_generation: includeGeneration })).data;
}

export async function listEvaluations(): Promise<EvaluationRun[]> {
  return (await api.get<{ items: EvaluationRun[] }>("/evaluation/runs")).data.items;
}

export async function getEvaluation(id: string): Promise<EvaluationRun> {
  return (await api.get<EvaluationRun>(`/evaluation/runs/${id}`)).data;
}