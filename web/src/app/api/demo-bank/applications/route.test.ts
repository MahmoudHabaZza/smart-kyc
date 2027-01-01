import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { POST } from "./route";

const sessionId = "11111111-1111-4111-8111-111111111111";
const verificationUrl =
  "https://client.example.test/client/redeem?token=synthetic-one-time-token";

function upstreamApplication(overrides: Record<string, unknown> = {}) {
  return {
    client_reference: "demo-bank-ref-123",
    application_id: "22222222-2222-4222-8222-222222222222",
    failures_remaining: 0,
    attempts: 0,
    created_at: "2026-01-01T00:00:00Z",
    session_id: sessionId,
    expires_at: "2026-01-01T00:15:00Z",
    verification_url: verificationUrl,
    ...overrides,
  };
}

describe("POST /api/demo-bank/applications", () => {
  beforeEach(() => {
    vi.stubEnv("NODE_ENV", "test");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("MOCK_BANK_URL", "http://mock-bank.internal:9000/");
    vi.stubEnv("DEMO_BANK_RETURN_URL", "");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("returns only verification_url and session_id on success and never sends a bank key from the browser", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(upstreamApplication()), { status: 201 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await POST();
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).toEqual({
      verification_url: verificationUrl,
      session_id: sessionId,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://mock-bank.internal:9000/applications");
    expect(init.method).toBe("POST");
    const headers = (init.headers ?? {}) as Record<string, string>;
    expect(headers["X-Platform-API-Key"]).toBeUndefined();
    const sentBody = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(sentBody.client_reference).toMatch(/^demo-bank-/);
    expect(sentBody.return_url).toBeUndefined();
  });

  it("passes DEMO_BANK_RETURN_URL when configured on the server", async () => {
    vi.stubEnv("DEMO_BANK_RETURN_URL", "http://127.0.0.1:3100/return");
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify(upstreamApplication()), { status: 201 }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const response = await POST();
    expect(response.status).toBe(200);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const sentBody = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(sentBody.return_url).toBe("http://127.0.0.1:3100/return");
  });

  it("returns 503 and does not call fetch when MOCK_BANK_URL is missing", async () => {
    vi.stubEnv("MOCK_BANK_URL", "");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const response = await POST();
    expect(response.status).toBe(503);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps upstream 5xx and network failures to safe generic errors without leaking details", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "bank stack trace secret" }), {
        status: 500,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const res500 = await POST();
    expect(res500.status).toBe(502);
    const body500 = JSON.stringify(await res500.json());
    expect(body500).not.toContain("stack");
    expect(body500).not.toContain("secret");

    fetchMock.mockRejectedValueOnce(new Error("connect ECONNREFUSED internal"));
    const resNetwork = await POST();
    expect(resNetwork.status).toBe(503);
    const bodyNetwork = JSON.stringify(await resNetwork.json());
    expect(bodyNetwork).not.toContain("ECONNREFUSED");
  });

  it("rejects unsafe or missing verification_url values", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(
            JSON.stringify(
              upstreamApplication({ verification_url: "javascript:alert(1)" }),
            ),
            { status: 201 },
          ),
        ),
    );
    const response = await POST();
    expect(response.status).toBe(502);
  });

  it("is off by default and refused in production without explicit allow", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    vi.stubEnv("DEMO_BANK_ENABLED", "");
    expect((await POST()).status).toBe(404);

    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "");
    expect((await POST()).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("allows production only with server-side opt-in and enabled flag", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(upstreamApplication()), { status: 201 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "true");

    const response = await POST();
    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
