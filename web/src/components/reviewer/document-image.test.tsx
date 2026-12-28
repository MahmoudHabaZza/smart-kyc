import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { ReviewerDocumentImage } from "./document-image";

const documentProp = { id: "doc-1", kind: "id_front", version: 1, created_at: "2026-01-01T00:00:00Z" };

vi.mock("@/lib/api/client", () => ({
  api: {
    reviewer: {
      document: vi.fn(),
    },
  },
}));

import { api } from "@/lib/api/client";

describe("ReviewerDocumentImage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("creates an object URL from an authenticated fetch and does not revoke it while mounted", async () => {
    const blob = new Blob(["img"], { type: "image/png" });
    vi.mocked(api.reviewer.document).mockResolvedValue(blob);
    const createSpy = vi.fn(() => "blob:synthetic");
    const revokeSpy = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL: createSpy, revokeObjectURL: revokeSpy });

    render(
      <LocaleProvider>
        <ReviewerDocumentImage token="tok" caseId="case-1" document={documentProp} reviewerEmail="a@b.test" />
      </LocaleProvider>,
    );

    await waitFor(() => expect(screen.getAllByRole("img").length).toBeGreaterThan(0));
    expect(api.reviewer.document).toHaveBeenCalledWith("tok", "case-1", "doc-1");
    expect(createSpy).toHaveBeenCalledWith(blob);
    expect(revokeSpy).not.toHaveBeenCalled();
  });

  it("revokes the object URL on unmount", async () => {
    const blob = new Blob(["img"], { type: "image/png" });
    vi.mocked(api.reviewer.document).mockResolvedValue(blob);
    const revokeSpy = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:synthetic"), revokeObjectURL: revokeSpy });

    const { unmount } = render(
      <LocaleProvider>
        <ReviewerDocumentImage token="tok" caseId="case-1" document={documentProp} reviewerEmail="a@b.test" />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getAllByRole("img").length).toBeGreaterThan(0));
    unmount();
    expect(revokeSpy).toHaveBeenCalledWith("blob:synthetic");
  });

  it("does not render a download control and marks the image draggable=false", async () => {
    const blob = new Blob(["img"], { type: "image/png" });
    vi.mocked(api.reviewer.document).mockResolvedValue(blob);
    vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:synthetic"), revokeObjectURL: vi.fn() });

    render(
      <LocaleProvider>
        <ReviewerDocumentImage token="tok" caseId="case-1" document={documentProp} reviewerEmail="a@b.test" />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getAllByRole("img").length).toBeGreaterThan(0));
    expect(document.querySelector("a[download]")).toBeNull();
    expect(screen.queryByRole("button", { name: /download/i })).toBeNull();
    const img = screen.getAllByRole("img")[0] as HTMLImageElement;
    expect(img.getAttribute("draggable")).toBe("false");
  });

  it("shows a friendly message when the image fails to load", async () => {
    const blob = new Blob(["img"], { type: "image/png" });
    vi.mocked(api.reviewer.document).mockResolvedValue(blob);
    vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:synthetic"), revokeObjectURL: vi.fn() });

    render(
      <LocaleProvider>
        <ReviewerDocumentImage token="tok" caseId="case-1" document={documentProp} reviewerEmail="a@b.test" />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getAllByRole("img").length).toBeGreaterThan(0));
    fireEvent.error(screen.getAllByRole("img")[0]);
    expect(await screen.findByText(/الصورة غير متاحة|This image is unavailable/)).toBeInTheDocument();
  });
});
