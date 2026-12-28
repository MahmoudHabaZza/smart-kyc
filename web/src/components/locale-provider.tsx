"use client";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  getLocale,
  messages,
  reviewerMessages,
  type Locale,
} from "@/i18n";
type Context = {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: (
    key: keyof typeof messages.en,
    values?: Record<string, string | number>,
  ) => string;
  rt: (
    key: keyof typeof reviewerMessages.en,
    values?: Record<string, string | number>,
  ) => string;
};
const LocaleContext = createContext<Context | null>(null);
export function LocaleProvider({ children }: { children: React.ReactNode }) {
  const [locale, set] = useState<Locale>(
    process.env.NEXT_PUBLIC_DEFAULT_LOCALE === "en" ? "en" : "ar",
  );
  useEffect(() => {
    set(getLocale());
  }, []);
  const setLocale = useCallback((next: Locale) => {
    sessionStorage.setItem("locale", next);
    set(next);
    document.documentElement.lang = next;
    document.documentElement.dir = next === "ar" ? "rtl" : "ltr";
  }, []);
  const value = useMemo(
    () => ({
      locale,
      setLocale,
      t: (
        key: keyof typeof messages.en,
        values?: Record<string, string | number>,
      ) => {
        let text = messages[locale][key] as string;
        for (const [name, val] of Object.entries(values ?? {}))
          text = text.replace(
            `{${name}}`,
            typeof val === "number"
              ? new Intl.NumberFormat(locale).format(val)
              : String(val),
          );
        return text;
      },
      rt: (
        key: keyof typeof reviewerMessages.en,
        values?: Record<string, string | number>,
      ) => {
        let text = reviewerMessages[locale][key] as string;
        for (const [name, val] of Object.entries(values ?? {}))
          text = text.replace(
            `{${name}}`,
            typeof val === "number"
              ? new Intl.NumberFormat(locale).format(val)
              : String(val),
          );
        return text;
      },
    }),
    [locale, setLocale],
  );
  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = locale === "ar" ? "rtl" : "ltr";
  }, [locale]);
  return (
    <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>
  );
}
export function useLocale() {
  const value = useContext(LocaleContext);
  if (!value) throw new Error("LocaleProvider missing");
  return value;
}
