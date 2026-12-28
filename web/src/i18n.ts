import en from "../messages/en.json";
import ar from "../messages/ar.json";
import reviewerEn from "../messages/reviewer/en.json";
import reviewerAr from "../messages/reviewer/ar.json";
export const messages = { en, ar };
export const reviewerMessages = { en: reviewerEn, ar: reviewerAr };
export type Locale = keyof typeof messages;
export function getLocale(): Locale {
  if (typeof window === "undefined")
    return process.env.NEXT_PUBLIC_DEFAULT_LOCALE === "en" ? "en" : "ar";
  return sessionStorage.getItem("locale") === "en" ? "en" : "ar";
}
