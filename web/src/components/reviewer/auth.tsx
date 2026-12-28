"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import { useLocale } from "@/components/locale-provider";
import { api } from "@/lib/api/client";
import type { ReviewerProfile } from "@/lib/api/reviewer-types";
import {
  clearReviewerSession,
  readReviewerSession,
} from "@/lib/reviewer/session";
import { useInactivityLogout } from "@/lib/reviewer/use-inactivity-logout";
import { ReviewerShell } from "./shell";

type ReviewerAuthValue = {
  token: string;
  profile: ReviewerProfile;
  logout: (expired?: boolean) => void;
};
const ReviewerAuthContext = createContext<ReviewerAuthValue | null>(null);
export function useReviewerAuth() {
  const value = useContext(ReviewerAuthContext);
  if (!value) throw new Error("ReviewerAuthContext is unavailable.");
  return value;
}

export function ReviewerLocaleGate({
  children,
  routeLocale,
}: {
  children: React.ReactNode;
  routeLocale: string;
}) {
  const locale = routeLocale === "en" ? "en" : "ar";
  const { locale: activeLocale, setLocale, rt } = useLocale();
  const pathname = usePathname();
  const router = useRouter();
  const publicRoute = pathname.endsWith("/login") || pathname.endsWith("/not-authorized");
  const [ready, setReady] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<ReviewerProfile | null>(null);
  const [checking, setChecking] = useState(!publicRoute);

  useEffect(() => {
    setLocale(locale);
    setReady(true);
  }, [locale, setLocale]);

  const returnTo = pathname;
  const sendToLogin = useCallback(
    (expired: boolean) => {
      clearReviewerSession();
      setToken(null);
      setProfile(null);
      const suffix = expired ? "&expired=1" : "";
      router.replace(`/${locale}/reviewer/login?returnTo=${encodeURIComponent(returnTo)}${suffix}`);
    },
    [locale, returnTo, router],
  );

  useEffect(() => {
    if (publicRoute || activeLocale !== locale) return;
    let cancelled = false;
    const hadStoredSession = sessionStorage.getItem("reviewer.session") !== null;
    const stored = readReviewerSession();
    if (!stored) {
      setChecking(false);
      router.replace(`/${locale}/reviewer/login?returnTo=${encodeURIComponent(returnTo)}${hadStoredSession ? "&expired=1" : ""}`);
      return;
    }
    setToken(stored.token);
    api.reviewer
      .me(stored.token)
      .then((current) => {
        if (cancelled) return;
        if (current.role !== "bank_reviewer" || !current.is_active) {
          clearReviewerSession();
          router.replace(`/${locale}/reviewer/not-authorized`);
          return;
        }
        setProfile(current);
      })
      .catch(() => {
        if (!cancelled) sendToLogin(true);
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeLocale, locale, publicRoute, returnTo, router, sendToLogin]);

  useEffect(() => {
    const onUnauthorized = () => sendToLogin(true);
    window.addEventListener("reviewer:unauthorized", onUnauthorized);
    return () => window.removeEventListener("reviewer:unauthorized", onUnauthorized);
  }, [sendToLogin]);

  const logout = useCallback((expired = false) => sendToLogin(expired), [sendToLogin]);
  useInactivityLogout(Boolean(token && profile && !publicRoute), () => logout(true));
  const contextValue = useMemo(
    () => token && profile ? { token, profile, logout } : null,
    [logout, profile, token],
  );

  if (!ready || activeLocale !== locale) return <div className="reviewer-loading" aria-live="polite">{rt("loading")}</div>;
  if (publicRoute) return <>{children}</>;
  if (checking || !contextValue) return <div className="reviewer-loading" aria-live="polite">{rt("loading")}</div>;

  return (
    <ReviewerAuthContext.Provider value={contextValue}>
      <ReviewerShell>{children}</ReviewerShell>
    </ReviewerAuthContext.Provider>
  );
}
