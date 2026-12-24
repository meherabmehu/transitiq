import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, buildUrl, describeError, onAuthRejected, setToken } from "./client";

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("api client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    setToken(null);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("builds same-origin URLs and drops empty parameters", () => {
    expect(buildUrl("/traffic", { horizon: 15, zone: undefined, q: "" })).toBe("/api/v1/traffic?horizon=15");
  });

  it("sends the bearer token only when one is stored", async () => {
    fetchMock.mockImplementation(async () => respond(200, { ok: true }));
    await api("/system/session");
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBeUndefined();
    setToken("secret-token");
    await api("/system/session");
    expect(fetchMock.mock.calls[1][1].headers.Authorization).toBe("Bearer secret-token");
  });

  it("normalises the backend error envelope", async () => {
    fetchMock.mockResolvedValue(
      respond(429, { error: { code: "IMPACT_QUEUE_FULL", message: "4 jobs queued.", details: {} } }, { "Retry-After": "60", "X-Request-ID": "r1" }),
    );
    const err = await api<never>("/impact/diversions", { method: "POST", body: {} }).catch((e: unknown) => e as ApiError);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(429);
    expect(err.code).toBe("IMPACT_QUEUE_FULL");
    expect(err.retryAfterS).toBe(60);
    expect(err.requestId).toBe("r1");
    expect(describeError(err).title).toBe("Server is busy");
    expect(describeError(err).body).toContain("60 s");
  });

  it("reports an unreachable server in plain words", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const err = await api<never>("/traffic").catch((e: unknown) => e as ApiError);
    expect(err.isNetwork).toBe(true);
    expect(describeError(err).title).toBe("Server unreachable");
  });

  it("tells listeners when a stored token is rejected", async () => {
    const seen = vi.fn();
    const off = onAuthRejected(seen);
    setToken("expired");
    fetchMock.mockResolvedValue(respond(401, { error: { code: "UNAUTHORIZED", message: "Invalid token." } }));
    await api("/incidents").catch(() => undefined);
    expect(seen).toHaveBeenCalledOnce();
    off();
  });
});
