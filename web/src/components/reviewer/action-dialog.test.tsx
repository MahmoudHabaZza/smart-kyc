import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { ApiError } from "@/lib/api/client";
import { ReviewerActionDialog } from "./action-dialog";

const actionMock = vi.fn();

vi.mock("./auth", () => ({
  useReviewerAuth: () => ({ token: "synthetic-reviewer-token" }),
}));

vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      reviewer: {
        ...actual.api.reviewer,
        action: (...args: unknown[]) => actionMock(...args),
      },
    },
  };
});

function renderDialog(action: "approve" | "reject" = "approve") {
  const onSuccess = vi.fn();
  const onClose = vi.fn();
  const onRefresh = vi.fn();
  render(
    <LocaleProvider>
      <ReviewerActionDialog
        caseId="11111111-1111-4111-8111-111111111111"
        action={action}
        onClose={onClose}
        onSuccess={onSuccess}
        onRefresh={onRefresh}
      />
    </LocaleProvider>,
  );
  return { onSuccess, onClose, onRefresh };
}

beforeEach(() => {
  sessionStorage.clear();
  sessionStorage.setItem("locale", "en");
  actionMock.mockReset();
  vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
  vi.stubEnv("DEMO_BANK_ENABLED", "");
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.clearAllMocks();
});

describe("ReviewerActionDialog justification bounds", () => {
  it("shows localized min hint and disables Confirm for 1..9 chars, enables at 10", () => {
    renderDialog();
    const textarea = screen.getByRole("textbox");
    const confirm = screen.getByRole("button", { name: "Confirm" });

    fireEvent.change(textarea, { target: { value: "123456789" } });
    expect(screen.getByTestId("justification-bounds-hint")).toHaveTextContent(
      "Enter at least 10 characters.",
    );
    expect(confirm).toBeDisabled();

    fireEvent.change(textarea, { target: { value: "1234567890" } });
    expect(screen.queryByTestId("justification-bounds-hint")).toBeNull();
    expect(confirm).toBeEnabled();
  });

  it("shows localized max hint and disables Confirm at 1001 chars, enables at 1000", () => {
    renderDialog();
    const textarea = screen.getByRole("textbox");
    const confirm = screen.getByRole("button", { name: "Confirm" });

    fireEvent.change(textarea, { target: { value: "x".repeat(1001) } });
    expect(screen.getByTestId("justification-bounds-hint")).toHaveTextContent(
      "Use no more than 1000 characters.",
    );
    expect(confirm).toBeDisabled();

    fireEvent.change(textarea, { target: { value: "x".repeat(1000) } });
    expect(screen.queryByTestId("justification-bounds-hint")).toBeNull();
    expect(confirm).toBeEnabled();
  });

  it("renders localized Arabic bounds messages", () => {
    sessionStorage.setItem("locale", "ar");
    renderDialog("reject");
    const textarea = screen.getByRole("textbox");
    fireEvent.change(textarea, { target: { value: "قصير" } });
    expect(screen.getByTestId("justification-bounds-hint").textContent).toContain(
      "١٠ أحرف",
    );
    fireEvent.change(textarea, { target: { value: "س".repeat(1001) } });
    expect(screen.getByTestId("justification-bounds-hint").textContent).toContain(
      "١٠٠٠",
    );
  });
});

describe("ReviewerActionDialog double-submit and network error", () => {
  it("sends only one request for rapid double submit", async () => {
    let release!: (value: { status: string }) => void;
    const pending = new Promise<{ status: string }>((resolve) => {
      release = resolve;
    });
    actionMock.mockReturnValue(pending);
    const { onSuccess } = renderDialog();
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "Reviewed synthetic evidence carefully" },
    });

    const form = screen.getByRole("textbox").closest("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    fireEvent.submit(form);

    expect(actionMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Submitting…" })).toBeDisabled();

    release({ status: "verified" });
    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    expect(actionMock).toHaveBeenCalledTimes(1);
  });

  it("shows localized network error and retries successfully", async () => {
    actionMock
      .mockRejectedValueOnce(new ApiError(0, "NETWORK_ERROR"))
      .mockResolvedValueOnce({ status: "verified" });
    const { onSuccess } = renderDialog();
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "Reviewed synthetic evidence carefully" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    expect(
      await screen.findByText(
        "The request could not reach the platform. Check your connection and retry.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith("verified"));
    expect(actionMock).toHaveBeenCalledTimes(2);
  });
});
