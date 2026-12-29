// Specific applicant-forbidden phrases (internal/reviewer vocabulary that must
// never appear in applicant-facing copy). Use phrase-level patterns with
// Unicode-aware boundaries so ordinary words (e.g. Arabic "متابعة" = continue)
// are not flagged.
export const applicantForbidden: { label: string; pattern: RegExp }[] = [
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

export function forbiddenHits(text: string): string[] {
  return applicantForbidden
    .filter(({ pattern }) => pattern.test(text))
    .map(({ label }) => label);
}

// Demo bank is applicant-facing: also forbid decision "reason" wording and raw
// SCREAMING_SNAKE_CASE reason codes on top of the applicant phrase list.
export const demoBankExtraForbidden: { label: string; pattern: RegExp }[] = [
  { label: "decision reason (en)", pattern: /\breasons?\b/iu },
  { label: "reason code (en)", pattern: /\breason_?codes?\b/iu },
  { label: "decision reason (ar)", pattern: /سبب|سباب/iu },
  { label: "raw reason code token", pattern: /\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/ },
];

export function demoBankForbiddenHits(text: string): string[] {
  const baseHits = forbiddenHits(text);
  const extraHits = demoBankExtraForbidden
    .filter(({ pattern }) => pattern.test(text))
    .map(({ label }) => label);
  return [...baseHits, ...extraHits];
}
