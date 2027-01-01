"use client";

import type { ReactNode } from "react";
import { useLocale } from "@/components/locale-provider";
import { useDemoBankCopy } from "@/lib/demo-bank/copy";

/**
 * Server pages already enforce isDemoBankEnabled() at request time. The shell
 * itself does not read build-time NEXT_PUBLIC_* env vars so runtime-only server
 * flags (DEMO_BANK_ENABLED) work in a single production image.
 */
export function DemoBankShell({
  children,
  enabled = true,
}: {
  children: ReactNode;
  enabled?: boolean;
}) {
  const { locale, setLocale, t } = useLocale();
  const dt = useDemoBankCopy();

  if (!enabled) {
    return (
      <div className="shell">
        <main>
          <section className="card">
            <h1>{t("notFoundTitle")}</h1>
          </section>
        </main>
      </div>
    );
  }

  return (
    <div className="db-canvas">
      <div className="db-phone" data-testid="demo-bank-shell">
        <div className="db-speaker" aria-hidden="true" />
        <header className="db-header">
          <div>
            <div className="db-brand">{dt("brand")}</div>
            <div className="db-subbrand">{dt("mobileTag")}</div>
          </div>
          <button
            type="button"
            className="lang"
            onClick={() => setLocale(locale === "ar" ? "en" : "ar")}
          >
            {locale === "ar" ? "English" : "العربية"}
          </button>
        </header>
        <main className="db-main">{children}</main>
        <div className="db-home-bar" aria-hidden="true" />
      </div>
    </div>
  );
}
