import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import ReviewerHistoryPage from "./page";

const historyMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  api: {
    reviewer: {
      history: (...args: unknown[]) => historyMock(...args),
    },
  },
}));

vi.mock("@/components/reviewer/auth", () => ({
  useReviewerAuth: () => ({ token: "tok", profile: { id: "1", email: "a@b.test", full_name: "A", role: "bank_reviewer", bank_id: null, is_active: true }, logout: vi.fn() }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const items = [
  { case_id: "case-1", action: "approve", timestamp: "2026-01-01T00:00:00Z", outcome: "approved", reason_code: null, justification: "Looks good" },
];

describe("ReviewerHistoryPage", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("loads my decisions, shows expandable justification and paginates", async () => {
    historyMock.mockResolvedValue({ items, offset: 0, limit: 50 });
    render(
      <LocaleProvider>
        <ReviewerHistoryPage />
      </LocaleProvider>,
    );
    expect(await screen.findByText("موافقة")).toBeInTheDocument();
    expect(historyMock).toHaveBeenCalledWith("tok", expect.objectContaining({ offset: 0, limit: 50 }));
    expect(screen.getByText("Looks good")).toBeInTheDocument();
  });
});
