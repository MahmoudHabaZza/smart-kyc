import { render, screen, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { DemoBankReturnClient } from "./return-client";
import { demoBankForbiddenHits } from "@/lib/forbidden-phrases";

let currentSearch = "";
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(currentSearch),
}));

const sessionId = "11111111-1111-4111-8111-111111111111";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("DemoBankReturnClient", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "test");
    window.history.replaceState(null, "", "/return");
    window.sessionStorage.setItem("locale", "en");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("treats query outcome as untrusted, shows the signed decision, saves session id and strips the query", async () => {
    currentSearch = `session_id=${sessionId}&outcome=rejected`;
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ state: "final", outcome: "verified", signatureVerified: true }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(
      <LocaleProvider>
        <DemoBankReturnClient />
      </LocaleProvider>,
    );
    expect(
      await screen.findByRole("heading", { name: "Your account is ready" }),
    ).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/demo-bank/decisions/${sessionId}`,
      expect.objectContaining({ method: "GET" }),
    );
    expect(window.sessionStorage.getItem("demoBank.sessionId")).toBe(sessionId);
    expect(window.location.search).toBe("");
    expect(window.location.pathname).toBe("/return");
    expect(demoBankForbiddenHits(container.textContent ?? "")).toEqual([]);
  });

  it("never trusts an outcome=verified query hint when the signed decision is rejected", async () => {
    currentSearch = `session_id=${sessionId}&outcome=verified`;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({ state: "final", outcome: "rejected", signatureVerified: true }),
      ),
    );
    render(
      <LocaleProvider>
        <DemoBankReturnClient />
      </LocaleProvider>,
    );
    expect(
      await screen.findByRole("heading", {
        name: "We could not approve your application",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Your account is ready")).toBeNull();
  });

  it("falls back to the session id remembered in sessionStorage when query has none", async () => {
    window.sessionStorage.setItem("demoBank.sessionId", sessionId);
    currentSearch = "";
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ state: "pending" }, 404),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(
      <LocaleProvider>
        <DemoBankReturnClient />
      </LocaleProvider>,
    );
    expect(
      await screen.findByRole("heading", {
        name: "Your result is not available yet",
      }),
    ).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/demo-bank/decisions/${sessionId}`,
      expect.objectContaining({ method: "GET" }),
    );
  });
});
