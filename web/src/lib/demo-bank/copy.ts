"use client";

import { useLocale } from "@/components/locale-provider";
import { demoBankMessages } from "@/i18n";

export type DemoBankKey = keyof typeof demoBankMessages.en;

export function useDemoBankCopy() {
  const { locale } = useLocale();
  return (key: DemoBankKey): string =>
    demoBankMessages[locale][key] as string;
}
