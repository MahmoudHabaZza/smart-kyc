import { afterEach, describe, expect, it, vi } from "vitest";

import { POST } from "./route";

describe("POST /api/dev-applications", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it("creates an application through the mock bank and returns the verification link payload", async () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("NEXT_PUBLIC_DEV_TOOLS", "true");
    vi.stubEnv("MOCK_BANK_URL", "http://mock-bank.test");

    const verificationUrl =
      "http://localhost:3000/client/redeem?token=tokn_test-secret-token";
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        client_reference: "ref-1",
        application_id: "app-1",
        failures_remaining: 0,
        attempts: 0,
        created_at: "2026-01-01T00:00:00Z",
        session_id: "ses-1",
        expires_at: "2026-01-01T00:15:00Z",
        verification_url: verificationUrl,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const response = await POST(
      new Request("http://localhost/api/dev-applications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ client_reference: "ref-1" }),
      }),
    );

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://mock-bank.test/applications",
      expect.objectContaining({
        method: "POST",
        cache: "no-store",
      }),
    );
    const body = await response.json();
    expect(body.verification_url).toBe(verificationUrl);
    expect(body.session_id).toBe("ses-1");
    expect(body.expires_at).toBe("2026-01-01T00:15:00Z");
  });
});
