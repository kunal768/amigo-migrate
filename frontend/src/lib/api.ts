// Same-origin API client. Cookie sessions + the CSRF header on every mutation.

import type { EngineRunChunks } from "./types"

export class ApiError extends Error {
  status: number
  /** What to fix, when the server lists it (a draft that doesn't validate, a DDL that fails its checks). */
  errors: string[]
  constructor(status: number, message: string, errors: string[] = []) {
    super(message)
    this.status = status
    this.errors = errors
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" }
  if (method !== "GET") headers["X-Amigo-Request"] = "1"
  if (body !== undefined) headers["Content-Type"] = "application/json"
  const res = import.meta.env.VITE_DEMO
    ? await (await import("@/demo/mock")).demoFetch(method, path, body)
    : await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  if (!res.ok) {
    let detail = res.statusText
    let errors: string[] = []
    try {
      const data = await res.json()
      detail = typeof data.detail === "string" ? data.detail
        : typeof data.detail?.message === "string" ? data.detail.message : JSON.stringify(data.detail)
      if (Array.isArray(data.detail?.errors)) errors = data.detail.errors.filter((e: unknown) => typeof e === "string")
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail, errors)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
}

/** One query definition for a run's chunk ledger, shared by every panel and started by the run page. */
export const chunksQuery = (runId: string) => ({
  queryKey: ["chunks", runId],
  queryFn: () => api.get<EngineRunChunks[]>(`/runs/${runId}/chunks`),
  // Live changes arrive as `chunks` events, and state changes invalidate this query explicitly,
  // so panels mounting right after the page's fetch reuse it instead of fetching 10k rows again.
  staleTime: 5_000,
})
