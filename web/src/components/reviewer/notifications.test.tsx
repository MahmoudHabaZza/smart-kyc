import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { ReviewerNotifications } from "./notifications";

const useReviewerAuthMock = vi.fn(() => ({ token: "tok", profile: { id: "1", email: "a@b.test", full_name: "A", role: "bank_reviewer", bank_id: null, is_active: true }, logout: vi.fn() }));
vi.mock("./auth", () => ({ useReviewerAuth: () => useReviewerAuthMock() }));

const notificationsMock = vi.fn();
const markReadMock = vi.fn();
const markAllMock = vi.fn();
const pushMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  api: {
    reviewer: {
      notifications: (...args: unknown[]) => notificationsMock(...args),
      markNotificationRead: (...args: unknown[]) => markReadMock(...args),
      markAllNotificationsRead: (...args: unknown[]) => markAllMock(...args),
    },
  },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
}));

const items = [
  { id: "n1", type: "case", task_id: "t1", case_id: "case-1", origin: "automated", reason_codes: [], created_at: "2026-01-01T00:00:00Z", read: false },
  { id: "n2", type: "case", task_id: "t1", case_id: "case-2", origin: "automated", reason_codes: [], created_at: "2026-01-01T01:00:00Z", read: true },
];

describe("ReviewerNotifications", () => {
  afterEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  });

  it("polls notifications, shows an unread badge, mark read, mark all read and click opens the case", async () => {
    notificationsMock.mockResolvedValue({ items });
    markReadMock.mockResolvedValue(undefined);
    markAllMock.mockResolvedValue(undefined);
    render(
      <LocaleProvider>
        <ReviewerNotifications />
      </LocaleProvider>,
    );
    await waitFor(() => expect(notificationsMock).toHaveBeenCalled());
    expect(await screen.findByRole("button", { name: /notifications|الإشعارات/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /notifications|الإشعارات/ }));
    expect((await screen.findAllByText(/الفحوص الآلية/)).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /Mark all as read|تحديد الكل كمقروء/ }));
    await waitFor(() => expect(markAllMock).toHaveBeenCalledWith("tok"));
    const itemButton = screen.getAllByRole("button").find((b) => b.textContent?.includes("الفحوص الآلية")) as HTMLElement;
    fireEvent.click(itemButton);
    await waitFor(() => expect(markReadMock).toHaveBeenCalledWith("tok", "n1"));
    expect(pushMock).toHaveBeenCalledWith(expect.stringContaining("/reviewer/cases/case-1"));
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
