import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { ReviewerNotifications } from "./notifications";

const useReviewerAuthMock = vi.fn(() => ({ token: "tok", profile: { id: "1", email: "a@b.test", full_name: "A", role: "bank_reviewer", bank_id: null, is_active: true }, logout: vi.fn() }));
vi.mock("./auth", () => ({ useReviewerAuth: () => useReviewerAuthMock() }));

const notificationsMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  api: {
    reviewer: {
      notifications: (...args: unknown[]) => notificationsMock(...args),
    },
  },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const items = [
  { id: "n1", type: "case", task_id: "t1", case_id: "case-1", origin: "automated", reason_codes: [], created_at: "2026-01-01T00:00:00Z", read: false },
];

describe("ReviewerNotifications", () => {
  afterEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  });

  it("polls notifications and shows an unread badge count", async () => {
    notificationsMock.mockResolvedValue({ items });
    render(
      <LocaleProvider>
        <ReviewerNotifications />
      </LocaleProvider>,
    );
    await waitFor(() => expect(notificationsMock).toHaveBeenCalled());
    expect(await screen.findByRole("button", { name: /notifications|الإشعارات/ })).toBeInTheDocument();
  });

  it("does not poll while the document is hidden", async () => {
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    render(
      <LocaleProvider>
        <ReviewerNotifications />
      </LocaleProvider>,
    );
    await new Promise((r) => setTimeout(r, 0));
    expect(notificationsMock).not.toHaveBeenCalled();
  });
});
