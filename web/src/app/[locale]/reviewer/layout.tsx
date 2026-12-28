import type { ReactNode } from "react";
import { ReviewerLocaleGate } from "@/components/reviewer/auth";

export const metadata = {
  robots: { index: false, follow: false },
};

export default async function ReviewerLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  return <ReviewerLocaleGate routeLocale={locale}>{children}</ReviewerLocaleGate>;
}
