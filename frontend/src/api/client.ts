/**
 * One HTTP client for the TransitIQ API.
 *
 * - Every call goes to the same origin under /api/v1 (the dev server and the backend both serve it).
 * - The bearer token lives in sessionStorage only and is never logged or put in a URL.
 * - Errors are normalised from the backend envelope {error: {code, message, details, request_id}}.
 */

export const API_BASE = "/api/v1";
const TOKEN_KEY = "transitiq.session.token";

export function getToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: the session simply does not persist */
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string | null;
  readonly retryAfterS: number | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId: string | null = null,
    retryAfterS: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
    this.retryAfterS = retryAfterS;
  }

  /** The server could not be reached at all (network failure, server stopped). */
  get isNetwork(): boolean {
    return this.status === 0;
  }
  get isAuth(): boolean {
    return this.status === 401;
  }
  get isForbidden(): boolean {
    return this.status === 403;
  }
  get isOverloaded(): boolean {
    return this.status === 429 || this.status === 503 || this.status === 504;
  }
}

/** Listeners told when the server rejects the stored token (expired or revoked). */
const authListeners = new Set<() => void>();
export function onAuthRejected(fn: () => void): () => void {
  authListeners.add(fn);
  return () => authListeners.delete(fn);
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  params?: Record<string, string | number | boolean | undefined | null>;
  signal?: AbortSignal;
  timeoutMs?: number;
  /** Send the bearer token (default true when one is stored). */
  auth?: boolean;
}

export function buildUrl(path: string, params?: RequestOptions["params"]): string {
  const url = new URL(API_BASE + path, window.location.origin);
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
    }
  }
  return url.pathname + url.search;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, params, signal, timeoutMs = 30_000, auth = true } = opts;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(new DOMException("timeout", "TimeoutError")), timeoutMs);
  const onAbort = () => controller.abort(signal?.reason);
  signal?.addEventListener("abort", onAbort, { once: true });

  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = auth ? getToken() : null;
  if (token) headers.Authorization = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(buildUrl(path, params), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (err) {
    if (signal?.aborted) throw err; // the caller cancelled: let the query library ignore it
    const timedOut = controller.signal.reason instanceof DOMException && controller.signal.reason.name === "TimeoutError";
    throw timedOut
      ? new ApiError(504, "TIMEOUT", "The server took too long to answer. It may be busy; try again in a moment.")
      : new ApiError(0, "NETWORK", "The TransitIQ server cannot be reached. Check that the backend is running.");
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }

  const requestId = res.headers.get("X-Request-ID");
  if (res.ok) {
    if (res.status === 204) return undefined as T;
    const type = res.headers.get("Content-Type") ?? "";
    return (type.includes("json") ? await res.json() : await res.text()) as T;
  }

  let code = `HTTP_${res.status}`;
  let message = res.statusText || "Request failed";
  let details: Record<string, unknown> = {};
  try {
    const payload = await res.json();
    if (payload?.error) {
      code = payload.error.code ?? code;
      message = payload.error.message ?? message;
      details = payload.error.details ?? {};
    }
  } catch {
    /* non-JSON error body: keep the status text */
  }
  const retry = Number(res.headers.get("Retry-After"));
  const error = new ApiError(res.status, code, message, details, requestId, Number.isFinite(retry) && retry > 0 ? retry : null);
  if (res.status === 401 && token) authListeners.forEach((fn) => fn());
  throw error;
}

/** Plain-language description of an error for people who are not developers. */
export function describeError(err: unknown): { title: string; body: string; retry: boolean } {
  if (!(err instanceof ApiError)) {
    return { title: "Something went wrong", body: "An unexpected problem occurred in the page. Reload to try again.", retry: true };
  }
  if (err.isNetwork) return { title: "Server unreachable", body: err.message, retry: true };
  switch (err.code) {
    case "TIMEOUT":
      return { title: "Request timed out", body: err.message, retry: true };
    case "RATE_LIMITED":
    case "IMPACT_QUEUE_FULL":
    case "QUEUE_FULL":
      return {
        title: "Server is busy",
        body: `${err.message}${err.retryAfterS ? ` Try again in about ${Math.ceil(err.retryAfterS)} s.` : ""}`,
        retry: true,
      };
    case "UNAUTHORIZED":
    case "AUTH_NOT_CONFIGURED":
      return { title: "Sign-in needed", body: "This action needs an operator sign-in. " + err.message, retry: false };
    case "FORBIDDEN":
      return { title: "Not permitted for your role", body: err.message, retry: false };
    case "DATASET_UNAVAILABLE":
      return {
        title: "Dataset not available on this server",
        body: `${err.message}${typeof err.details.hint === "string" ? ` ${err.details.hint}` : ""}`,
        retry: false,
      };
    case "PREDICTION_UNAVAILABLE":
      return { title: "Forecast unavailable", body: err.message, retry: true };
    case "RESULTS_UNAVAILABLE":
      return { title: "No stored results yet", body: err.message, retry: false };
    case "OUT_OF_COVERAGE":
      return { title: "Outside the study area", body: err.message, retry: false };
    default:
      return { title: err.status >= 500 ? "Server problem" : "Request not accepted", body: err.message, retry: err.status >= 500 };
  }
}
