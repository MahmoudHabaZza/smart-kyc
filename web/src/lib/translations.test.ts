import { describe, expect, it } from "vitest";
import { messages, reviewerMessages } from "@/i18n";
import { errorKey } from "@/lib/errors";

// Specific applicant-forbidden phrases (internal/reviewer vocabulary that must
// never appear in applicant-facing copy). Use phrase-level patterns with
// Unicode-aware boundaries so ordinary words (e.g. Arabic "متابعة" = continue)
// are not flagged.
const applicantForbidden: { label: string; pattern: RegExp }[] = [
  // English internal terms
  { label: "blacklist", pattern: /\bblacklist(?:ed|ing)?\b/iu },
  { label: "watchlist", pattern: /\bwatch\s*list(?:ed|ing)?\b/iu },
  { label: "government records/check", pattern: /\bgovernment\s+(?:records?|checks?|databases?|sources?)\b/iu },
  { label: "government (generic)", pattern: /\bgovernment\b/iu },
  { label: "screening", pattern: /\bscreen(?:ing|ed)?\b/iu },
  { label: "security check", pattern: /\bsecurity\s+check\b/iu },
  { label: "risk score/rating", pattern: /\brisk\s+(?:score|rating|level|assessment)\b/iu },
  { label: "risk (generic)", pattern: /\brisk\b/iu },
  { label: "score", pattern: /\bscore\b/iu },
  { label: "threshold", pattern: /\bthreshold\b/iu },
  { label: "compliance list", pattern: /\bcompliance\s+list\b/iu },
  // Arabic internal terms (specific phrases / forms; avoid bare "متابعة")
  { label: "blacklist (ar)", pattern: /قائمة\s+سوداء/iu },
  { label: "watchlist (ar)", pattern: /قائمة\s+مراقبة/iu },
  { label: "government records (ar)", pattern: /سجلات\s+حكومية/iu },
  { label: "government (ar)", pattern: /جهات?\s+حكومية|حكومي(?:ة|ون)?/iu },
  { label: "security screening (ar)", pattern: /فحص\s+أمني/iu },
  { label: "screening/check (ar)", pattern: /فحص\s+أمني|فحص\s+قوائم/iu },
  { label: "risk (ar)", pattern: /مخاطر|خطورة/iu },
  { label: "score (ar)", pattern: /درجة\s+(?:المخاطر|التقييم|الائتمان)|نتيجة\s+التقييم/iu },
  { label: "threshold (ar)", pattern: /عتبة|حد\s+مقبول/iu },
  { label: "compliance list (ar)", pattern: /قائمة\s+امتثال/iu },
];

function forbiddenHits(text: string): string[] {
  return applicantForbidden
    .filter(({ pattern }) => pattern.test(text))
    .map(({ label }) => label);
}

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

