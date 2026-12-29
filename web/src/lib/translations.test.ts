import { describe, expect, it } from "vitest";
import { demoBankMessages, messages, reviewerMessages } from "@/i18n";
import { errorKey } from "@/lib/errors";
import { demoBankForbiddenHits, forbiddenHits } from "@/lib/forbidden-phrases";

describe("applicant translation safety", () => {
  it("keeps applicant translations and mapped messages free of internal terminology", () => {
    for (const locale of Object.keys(messages) as (keyof typeof messages)[]) {
      for (const [key, value] of Object.entries(messages[locale])) {
        expect(forbiddenHits(`${key} ${value}`), `${locale}.${key}`).toEqual([]);
      }
    }
    for (const code of [
      "DATA_MISMATCH",
      "FORGERY_SUSPECTED",
      "LIVENESS_SUSPECTED",
      "GOVERNMENT_UNAVAILABLE",
    ]) {
      const message = messages.en[errorKey(code) as keyof typeof messages.en];
      expect(message).toBeTruthy();
      expect(forbiddenHits(String(message)), code).toEqual([]);
    }
  });

  it("keeps reviewer-only copy in the reviewer namespace", () => {
    expect("reviewer" in messages.en).toBe(false);
    expect(Object.keys(reviewerMessages.en).length).toBeGreaterThan(0);
    for (const locale of Object.keys(messages) as (keyof typeof messages)[]) {
      for (const value of Object.values(messages[locale])) {
        expect(forbiddenHits(String(value))).toEqual([]);
      }
    }
  });

  it("keeps demo bank copy free of internal phrases and decision reasons in ar and en", () => {
    for (const locale of Object.keys(demoBankMessages) as (keyof typeof demoBankMessages)[]) {
      for (const [key, value] of Object.entries(demoBankMessages[locale])) {
        expect(demoBankForbiddenHits(`${key} ${value}`), `${locale}.${key}`).toEqual([]);
      }
    }
  });
});

describe("forbidden-word detector", () => {
  it("flags real internal leaks in both languages", () => {
    const leaks = [
      "This applicant is on a blacklist",
      "Matched a watchlist record",
      "Checked against government records",
      "Failed screening process",
      "Security check failed",
      "risk score is high",
      "The score is below threshold",
      "compliance list match",
      "الاسم موجود في قائمة سوداء",
      "موجود في قائمة مراقبة",
      "تمت المراجعة مع سجلات حكومية",
      "جهة حكومية رفضت الطلب",
      "فشل فحص أمني",
      "درجة المخاطر مرتفعة",
      "نتيجة التقييم منخفضة",
      "تجاوزت العتبة",
      "مطابقة في قائمة امتثال",
    ];
    for (const sample of leaks) {
      expect(forbiddenHits(sample).length, sample).toBeGreaterThan(0);
    }
  });

  it("does not flag ordinary applicant words", () => {
    const safe = [
      "قبل المتابعة", // before continuing (common Arabic CTA)
      "متابعة", // continue/follow-through
      "يمكنك المتابعة الآن",
      "Continue",
      "Please continue to the next step",
      "Review your details", // English "review" is fine in applicant context? no reviewer namespace term; pattern doesn't include review
      "Take another photo",
      "حاول مرة أخرى",
    ];
    for (const sample of safe) {
      expect(forbiddenHits(sample), sample).toEqual([]);
    }
  });
});

