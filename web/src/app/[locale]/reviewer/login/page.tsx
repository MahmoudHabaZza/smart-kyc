"use client";

import { useCallback, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useLocale } from "@/components/locale-provider";
import { api, ApiError } from "@/lib/api/client";
import { clearReviewerSession, saveReviewerSession } from "@/lib/reviewer/session";

export default function ReviewerLoginPage() {
  const { locale, setLocale, rt } = useLocale();
  const router = useRouter();
  const search = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"sessionExpired" | "rateLimited" | "loginFailed" | null>(search.get("expired") ? "sessionExpired" : null);
  const returnToCandidate = search.get("returnTo") ?? `/${locale}/reviewer`;
  const returnTo = returnToCandidate.startsWith(`/${locale}/reviewer/`) || returnToCandidate === `/${locale}/reviewer`
    ? returnToCandidate
    : `/${locale}/reviewer`;

  const submit = useCallback(async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.reviewer.login(email, password);
      saveReviewerSession({ token: result.access_token, expiresAt: Date.now() + result.expires_in * 1000 });
      const profile = await api.reviewer.me(result.access_token);
      if (profile.role !== "bank_reviewer") {
        clearReviewerSession();
        router.replace(`/${locale}/reviewer/not-authorized`);
        return;
      }
      router.replace(returnTo);
    } catch (caught) {
      clearReviewerSession();
        setError(caught instanceof ApiError && caught.status === 429 ? "rateLimited" : "loginFailed");
    } finally {
      setBusy(false);
      setPassword("");
    }
  }, [busy, email, locale, password, returnTo, router]);

  return (
    <main className="reviewer-auth-page">
      <section className="reviewer-card reviewer-login-card" aria-labelledby="reviewer-login-title">
        <div className="reviewer-auth-tools">
          <button className="reviewer-link-button" type="button" onClick={() => setLocale(locale === "ar" ? "en" : "ar")}>
            {locale === "ar" ? "English" : "العربية"}
          </button>
        </div>
        <h1 id="reviewer-login-title">{rt("loginTitle")}</h1>
        <p>{rt("loginIntro")}</p>
        {error && <div className="reviewer-alert" role="alert">{rt(error)}</div>}
        <form className="reviewer-form" onSubmit={(event) => void submit(event)}>
          <label className="reviewer-field">
            <span>{rt("email")}</span>
            <input type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} />
          </label>
          <label className="reviewer-field">
            <span>{rt("password")}</span>
            <input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} />
          </label>
          <button className="reviewer-button primary" type="submit" disabled={busy}>
            {busy ? rt("signingIn") : rt("signIn")}
          </button>
        </form>
      </section>
    </main>
  );
}
