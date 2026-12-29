import { fireEvent, render, screen, waitFor, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { DemoBankHome } from "./home";
import { redirectBrowser } from "@/lib/demo-bank/navigate";
import { demoBankForbiddenHits } from "@/lib/forbidden-phrases";

const sessionId = "11111111-1111-4111-8111-111111111111";
const verificationUrl =
  "https://platform.example.test/client/redeem?token=synthetic-launch-token-999";

vi.mock("@/lib/demo-bank/navigate", () => ({
  redirectBrowser: vi.fn(),
}));

describe("DemoBankHome", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.clearAllMocks();
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  for (const [locale, label, alertText] of [
    ["ar", "فتح حساب جديد", "تعذّر بدء طلبك الآن. يرجى المحاولة مرة أخرى."],
    ["en", "Open new account", "We could not start your application right now. Please try again."],
  ] as const) {
    it(`opens a new account via server route and redirects without storing tokens (${locale})`, async () => {
      window.sessionStorage.setItem("locale", locale);
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            verification_url: verificationUrl,
            session_id: sessionId,
          }),
          { status: 200 },
        ),
      );
      vi.stubGlobal("fetch", fetchMock);
      const { container } = render(
        <LocaleProvider>
          <DemoBankHome />
        </LocaleProvider>,
      );
      const button = await screen.findByRole("button", { name: label });
      fireEvent.click(button);
      await waitFor(() => expect(redirectBrowser).toHaveBeenCalledWith(verificationUrl));
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/demo-bank/applications",
        expect.objectContaining({ method: "POST" }),
      );
      expect(window.sessionStorage.getItem("demoBank.sessionId")).toBe(sessionId);
      const stored = JSON.stringify(window.sessionStorage);
      expect(stored).not.toContain("synthetic-launch-token-999");
      expect(demoBankForbiddenHits(container.textContent ?? "")).toEqual([]);
    });

    it(`shows a safe generic error in ${locale} when the route handler fails`, async () => {
      window.sessionStorage.setItem("locale", locale);
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(new Response("{}", { status: 503 })),
      );
      render(
        <LocaleProvider>
          <DemoBankHome />
        </LocaleProvider>,
      );
      fireEvent.click(await screen.findByRole("button", { name: label }));
      expect(await screen.findByRole("alert")).toHaveTextContent(alertText);
      expect(redirectBrowser).not.toHaveBeenCalled();
    });
  }

  it("offers resume from sessionStorage when a session is saved on this device", async () => {
    window.sessionStorage.setItem("demoBank.sessionId", sessionId);
    render(
      <LocaleProvider>
        <DemoBankHome />
      </LocaleProvider>,
    );
    const resume = await screen.findByRole("link", {
      name: /عرض حالة الطلب|View application status/,
    });
    expect(resume).toHaveAttribute("href", "/return");
  });

  it("renders only not-found when the demo bank flag is disabled or in production", () => {
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    const { unmount } = render(
      <LocaleProvider>
        <DemoBankHome />
      </LocaleProvider>,
    );
    expect(screen.queryByTestId("demo-bank-shell")).toBeNull();
    unmount();
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "production");
    render(
      <LocaleProvider>
        <DemoBankHome />
      </LocaleProvider>,
    );
    expect(screen.queryByTestId("demo-bank-shell")).toBeNull();
  });
});
