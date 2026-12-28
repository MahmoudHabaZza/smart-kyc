"use client";

import Link from "next/link";
import { useLocale } from "@/components/locale-provider";

export default function ReviewerNotAuthorizedPage() {
  const { locale, rt } = useLocale();
  return (
    <main className="reviewer-auth-page">
      <section className="reviewer-card" role="status">
        <h1>{rt("notReviewer")}</h1>
        <Link className="reviewer-button primary" href={`/${locale}/reviewer/login`}>{rt("signIn")}</Link>
      </section>
    </main>
  );
}
