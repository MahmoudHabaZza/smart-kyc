import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";
import { LocaleProvider } from "@/components/locale-provider";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages } from "next-intl/server";
import { QueryProvider } from "@/components/query-provider";
const cairoArabic = localFont({
  src: "../../node_modules/@fontsource/cairo/files/cairo-arabic-400-normal.woff2",
  display: "swap",
  variable: "--font-cairo-ar",
});
const cairoLatin = localFont({
  src: "../../node_modules/@fontsource/cairo/files/cairo-latin-400-normal.woff2",
  display: "swap",
  variable: "--font-cairo-latin",
});
export const metadata: Metadata = {
  title: "Smart e-KYC",
  description: "Secure identity verification",
};
export default async function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const locale = await getLocale();
  const localized = await getMessages();
  return (
    <html
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
      className={`${cairoArabic.variable} ${cairoLatin.variable}`}
    >
      <body>
        <NextIntlClientProvider messages={localized}>
          <QueryProvider>
            <LocaleProvider>{children}</LocaleProvider>
          </QueryProvider>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
