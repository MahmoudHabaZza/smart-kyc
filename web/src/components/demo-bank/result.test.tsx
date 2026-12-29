import { render, screen, waitFor, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/components/locale-provider";
import { demoBankForbiddenHits } from "@/lib/forbidden-phrases";
import { DemoBankResult } from "./result";

const sessionId = "11111111-1111-4111-8111-111111111111";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderResult(
  locale: "ar" | "en",
  sessionIdProp: string | null = sessionId,
  outcomeHint: string | null = null,
) {
  window.sessionStorage.setItem("locale", locale);
  return render(
    <LocaleProvider>
      <DemoBankResult sessionId={sessionIdProp} outcomeHint={outcomeHint} />
    </LocaleProvider>,
  );
}

describe("DemoBankResult", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  const cases: {
    name: string;
    payload: unknown;
    status?: number;
    hint?: string | null;
    arHeading: string;
    enHeading: string;
    badge: boolean;
  }[] = [
    {
      name: "verified with signature badge",
      payload: { state: "final", outcome: "verified", signatureVerified: true },
      arHeading: "حسابك جاهز",
      enHeading: "Your account is ready",
      badge: true,
    },
    {
      name: "rejected generic only",
      payload: {
        state: "final",
        outcome: "rejected",
        signatureVerified: true,
        reason_codes: ["BLACKLIST_MATCH", "FORGERY_SUSPECTED"],
        reason: "BLACKLIST_MATCH",
      },
      arHeading: "تعذّر قبول طلبك",
      enHeading: "We could not approve your application",
      badge: false,
    },
    {
      name: "pending review when redirect hint is pending_review",
      payload: { state: "pending" },
      status: 404,
      hint: "pending_review",
      arHeading: "طلبك قيد المراجعة",
      enHeading: "Your application is being reviewed",
      badge: false,
    },
    {
      name: "pending when no hint is available",
      payload: { state: "pending" },
      status: 404,
      hint: null,
      arHeading: "النتيجة غير متاحة بعد",
      enHeading: "Your result is not available yet",
      badge: false,
    },
    {
      name: "cancelled",
      payload: { state: "final", outcome: "cancelled", signatureVerified: true },
      arHeading: "تم إلغاء طلبك",
      enHeading: "Your request was cancelled",
      badge: false,
    },
    {
      name: "unknown state",
      payload: { state: "unknown", outcome: "unknown", signatureVerified: true },
      arHeading: "لا يمكن تأكيد النتيجة النهائية بعد",
      enHeading: "We cannot confirm a final result yet",
      badge: false,
    },
    {
      name: "unavailable service",
      payload: { state: "unavailable" },
      status: 503,
      arHeading: "تعذّر الاطلاع على النتيجة الآن",
      enHeading: "We could not check your result just now",
      badge: false,
    },
  ];

  for (const locale of ["ar", "en"] as const) {
    describe(`locale ${locale}`, () => {
      for (const item of cases) {
        it(`renders ${item.name} in ${locale} and passes forbidden-word scan`, async () => {
          vi.stubGlobal(
            "fetch",
            vi
              .fn()
              .mockResolvedValue(
                jsonResponse(item.payload, item.status ?? 200),
              ),
          );
          const { container } = renderResult(
            locale,
            sessionId,
            item.hint ?? null,
          );
          const heading =
            locale === "ar" ? item.arHeading : item.enHeading;
          expect(
            await screen.findByRole("heading", { name: heading }),
          ).toBeInTheDocument();
          const text = container.textContent ?? "";
          expect(demoBankForbiddenHits(text)).toEqual([]);
          expect(text).not.toContain("BLACKLIST");
          expect(text).not.toContain("FORGERY");
          expect(text).not.toContain("reason");
          expect(text).not.toMatch(/سبب|سباب/);
          const badge = screen.queryByTestId("signature-badge");
          if (item.badge) {
            expect(badge).toHaveTextContent(
              locale === "ar" ? "تم التحقق من التوقيع" : "Signature verified",
            );
          } else {
            expect(badge).toBeNull();
          }
        });
      }

      it("shows verified without a signature badge when mock bank does not report signature verified", async () => {
        vi.stubGlobal(
          "fetch",
          vi
            .fn()
            .mockResolvedValue(
              jsonResponse({
                state: "final",
                outcome: "verified",
                signatureVerified: false,
              }),
            ),
        );
        renderResult(locale);
        expect(
          await screen.findByRole("heading", {
            name:
              locale === "ar" ? "حسابك جاهز" : "Your account is ready",
          }),
        ).toBeInTheDocument();
        expect(screen.queryByTestId("signature-badge")).toBeNull();
      });

      it("shows no-session guidance when sessionId is null and does not poll", async () => {
        const fetchMock = vi.fn();
        vi.stubGlobal("fetch", fetchMock);
        renderResult(locale, null);
        expect(
          await screen.findByRole("heading", {
            name:
              locale === "ar"
                ? "لا يوجد طلب محفوظ على هذا الجهاز"
                : "No application saved on this device",
          }),
        ).toBeInTheDocument();
        expect(fetchMock).not.toHaveBeenCalled();
      });

      it("shows generic not-found state when demo bank feature flag is off", () => {
        vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
        renderResult(locale);
        expect(screen.queryByTestId("demo-bank-shell")).toBeNull();
      });

      it("refuses to render demo bank inside production builds", () => {
        vi.stubEnv("NODE_ENV", "production");
        renderResult(locale);
        expect(screen.queryByTestId("demo-bank-shell")).toBeNull();
      });
    });
  }

  it("switches language without changing the signed outcome", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          jsonResponse({
            state: "final",
            outcome: "cancelled",
            signatureVerified: true,
          }),
        ),
    );
    renderResult("ar");
    await screen.findByRole("heading", { name: "تم إلغاء طلبك" });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "English" })).toBeVisible(),
    );
    screen.getByRole("button", { name: "English" }).click();
    expect(
      await screen.findByRole("heading", {
        name: "Your request was cancelled",
      }),
    ).toBeInTheDocument();
  });
});
