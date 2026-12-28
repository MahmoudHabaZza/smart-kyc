"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useLocale } from "@/components/locale-provider";
import { ReviewerNotifications } from "./notifications";
import { useReviewerAuth } from "./auth";

export function ReviewerShell({ children }: { children: React.ReactNode }) {
  const { locale, setLocale, rt } = useLocale();
  const { profile, logout } = useReviewerAuth();
  const pathname = usePathname();
  const router = useRouter();
  function switchLocale(next: "ar" | "en") {
    setLocale(next);
    router.replace(pathname.replace(/^\/(ar|en)/, `/${next}`));
  }
  return (
    <div className="reviewer-app" dir={locale === "ar" ? "rtl" : "ltr"}>
      <header className="reviewer-topbar">
        <Link className="reviewer-brand" href={`/${locale}/reviewer`}>{rt("brand")}</Link>
        <nav className="reviewer-primary-nav" aria-label={rt("brand")}>
          <Link href={`/${locale}/reviewer`}>{rt("queue")}</Link>
          <Link href={`/${locale}/reviewer/history`}>{rt("history")}</Link>
        </nav>
        <div className="reviewer-user-tools">
          <ReviewerNotifications />
          <span className="reviewer-user-name">{profile.full_name || profile.email}</span>
          <button className="reviewer-icon-button reviewer-lang" type="button" onClick={() => switchLocale(locale === "ar" ? "en" : "ar")}>
            {locale === "ar" ? "English" : "العربية"}
          </button>
          <button className="reviewer-link-button" type="button" onClick={() => logout(false)}>{rt("signOut")}</button>
        </div>
      </header>
      <main className="reviewer-main">{children}</main>
    </div>
  );
}
