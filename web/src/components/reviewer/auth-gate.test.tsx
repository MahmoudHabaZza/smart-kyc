import { render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { ReviewerLocaleGate } from "./auth";

const replaceMock = vi.fn();

vi.mock("next/navigation", () => ({
  usePathname: () => "/en/reviewer",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
}));

const meMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  api: {
    reviewer: {
      me: (...args: unknown[]) => meMock(...args),
    },
  },
}));

function storeSession(token: string) {
  sessionStorage.setItem("reviewer.session", JSON.stringify({ token, expiresAt: Date.now() + 60_000_000 }));
}

afterEach(() => {
  sessionStorage.clear();
  vi.clearAllMocks();
});

describe("ReviewerLocaleGate role guard", () => {
  it("sends to login when no reviewer session exists", () => {
    render(
      <LocaleProvider>
        <ReviewerLocaleGate routeLocale="en">
          <p>children</p>
        </ReviewerLocaleGate>
      </LocaleProvider>,
    );
    expect(replaceMock).toHaveBeenCalledWith(expect.stringContaining("/en/reviewer/login"));
  });

  it("routes a non-reviewer role to the not-authorized screen", async () => {
    storeSession("synthetic-token");
    meMock.mockResolvedValue({ id: "1", email: "a@b.test", full_name: "A", role: "admin", bank_id: null, is_active: true });
    render(
      <LocaleProvider>
        <ReviewerLocaleGate routeLocale="en">
          <p>children</p>
        </ReviewerLocaleGate>
      </LocaleProvider>,
    );
    await waitFor(() => expect(replaceMock).toHaveBeenCalled());
    expect(replaceMock).toHaveBeenCalledWith(expect.stringContaining("/en/reviewer/not-authorized"));
  });

  it("rejects an inactive reviewer profile", async () => {
    storeSession("synthetic-token");
    meMock.mockResolvedValue({ id: "1", email: "a@b.test", full_name: "A", role: "bank_reviewer", bank_id: null, is_active: false });
    render(
      <LocaleProvider>
        <ReviewerLocaleGate routeLocale="en">
          <p>children</p>
        </ReviewerLocaleGate>
      </LocaleProvider>,
    );
    await waitFor(() => expect(replaceMock).toHaveBeenCalled());
    expect(replaceMock).toHaveBeenCalledWith(expect.stringContaining("/en/reviewer/not-authorized"));
  });
});
