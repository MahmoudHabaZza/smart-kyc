import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "./route";

const sessionId = "11111111-1111-4111-8111-111111111111";

function params(id: string = sessionId) {
  return { params: Promise.resolve({ sessionId: id }) };
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    delivery_id: "33333333-3333-4333-8333-333333333333",
    decision_id: "44444444-4444-4444-8444-444444444444",
    session_id: sessionId,
    client_reference: "demo-bank-ref-123",
    outcome: "verified",
    kid: "synthetic-kid",
    signature_verified: true,
    received_at: "2026-01-01T00:01:00Z",
    delivery_attempts: 1,
    payload: {
      outcome: "verified",
      version: 1,
      summary: { id_document: true, biometric: true, automated_checks: true },
    },
    signature: "synthetic-ed25519-signature",
    canonical_json: '{"outcome":"verified"}',
    ...overrides,
  };
}

describe("GET /api/demo-bank/decisions/[sessionId]", () => {
  beforeEach(() => {
    vi.stubEnv("NODE_ENV", "test");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("MOCK_BANK_URL", "http://mock-bank.internal:9000");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("returns the verified outcome and signature flag on a FINAL signed decision", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify(detail()), { status: 200 }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET(new Request("http://localhost/api"), params());
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).toEqual({
      state: "final",
      outcome: "verified",
      signatureVerified: true,
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `http://mock-bank.internal:9000/decisions/${sessionId}`,
    );
  });

  it("never forwards reason_codes, signature or payload fields on rejected decisions", async () => {
    const rejected = detail({
      outcome: "rejected",
      signature_verified: true,
      payload: {
        outcome: "rejected",
        reason_codes: ["BLACKLIST_MATCH", "DATA_MISMATCH"],
      },
    });
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(new Response(JSON.stringify(rejected), { status: 200 })),
    );
    const response = await GET(new Request("http://localhost/api"), params());
    expect(response.status).toBe(200);
    const raw = JSON.stringify(await response.json());
    expect(raw).not.toContain("reason");
    expect(raw).not.toContain("BLACKLIST");
    expect(raw).not.toContain("DATA_MISMATCH");
    expect(raw).not.toContain("signature\"");
    expect(JSON.parse(raw)).toEqual({
      state: "final",
      outcome: "rejected",
      signatureVerified: true,
    });
  });

  it("reports signatureVerified=false only when the mock bank does not report it", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(
            JSON.stringify(detail({ signature_verified: false })),
            { status: 200 },
          ),
        ),
    );
    const response = await GET(new Request("http://localhost/api"), params());
    expect(await response.json()).toEqual({
      state: "final",
      outcome: "verified",
      signatureVerified: false,
    });
  });

  it("returns 404 not-yet-available as a pending state when the webhook has not arrived", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(
            JSON.stringify({ detail: "No accepted decision for this session." }),
            { status: 404 },
          ),
        ),
    );
    const response = await GET(new Request("http://localhost/api"), params());
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ state: "pending" });
  });

  it("maps upstream 5xx and network errors to unavailable without upstream text", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "internal db failure" }), {
        status: 503,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const res503 = await GET(new Request("http://localhost/api"), params());
    expect(res503.status).toBe(502);
    expect(JSON.stringify(await res503.json())).not.toContain("internal db");

    fetchMock.mockRejectedValueOnce(new Error("socket hang up internal host"));
    const resNet = await GET(new Request("http://localhost/api"), params());
    expect(resNet.status).toBe(503);
    expect(await resNet.json()).toEqual({ state: "unavailable" });
  });

  it("returns 503 when MOCK_BANK_URL is missing and does not fetch", async () => {
    vi.stubEnv("MOCK_BANK_URL", "");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const response = await GET(new Request("http://localhost/api"), params());
    expect(response.status).toBe(503);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects invalid session ids before calling the mock bank", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    for (const bad of ["../admin", "a/b", "", "x".repeat(80)]) {
      const response = await GET(
        new Request("http://localhost/api"),
        params(bad),
      );
      expect(response.status).toBe(400);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps unknown outcomes and mismatched session ids to a safe unknown state", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify(
              detail({
                outcome: "resubmission_required",
                payload: { outcome: "resubmission_required" },
              }),
            ),
            { status: 200 },
          ),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify(
              detail({ session_id: "99999999-9999-4999-8999-999999999999" }),
            ),
            { status: 200 },
          ),
        ),
    );
    const first = await GET(new Request("http://localhost/api"), params());
    expect(await first.json()).toMatchObject({
      state: "unknown",
      outcome: "unknown",
    });
    const second = await GET(new Request("http://localhost/api"), params());
    expect(await second.json()).toMatchObject({
      state: "unknown",
      outcome: "unknown",
    });
  });

  it("is off by default and refused in production without explicit allow", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    vi.stubEnv("DEMO_BANK_ENABLED", "");
    expect(
      (await GET(new Request("http://localhost/api"), params())).status,
    ).toBe(404);
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "");
    expect(
      (await GET(new Request("http://localhost/api"), params())).status,
    ).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("allows production only with server-side opt-in and enabled flag", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify(detail()), { status: 200 })),
    );
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "true");
    const response = await GET(new Request("http://localhost/api"), params());
    expect(response.status).toBe(200);
    expect((await response.json()).state).toBe("final");
  });
});
