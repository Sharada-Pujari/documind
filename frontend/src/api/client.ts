import axios from "axios";

// Relative base URL: the Vite dev server proxies `/api` to the backend, and a
// production reverse proxy is expected to do the same.
export const api = axios.create({
  baseURL: "/api",
  timeout: 15_000,
});

export interface DependencyStatus {
  ok: boolean;
  error: string | null;
}

export interface Readiness {
  status: "ready" | "degraded";
  postgres: DependencyStatus;
  qdrant: DependencyStatus;
}

export interface Health {
  status: string;
  app: string;
  version: string;
}

export async function fetchHealth(): Promise<Health> {
  const { data } = await api.get<Health>("/health");
  return data;
}

/** The backend answers 503 with a valid body when a dependency is down. */
export async function fetchReadiness(): Promise<Readiness> {
  const res = await api.get<Readiness>("/health/ready", {
    validateStatus: (s) => s === 200 || s === 503,
  });
  return res.data;
}
