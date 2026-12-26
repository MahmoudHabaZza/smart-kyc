import { getRequestConfig } from "next-intl/server";
import en from "../../messages/en.json";
import ar from "../../messages/ar.json";
export default getRequestConfig(async () => {
  const locale = process.env.NEXT_PUBLIC_DEFAULT_LOCALE === "en" ? "en" : "ar";
  return { locale, messages: locale === "en" ? en : ar };
});
