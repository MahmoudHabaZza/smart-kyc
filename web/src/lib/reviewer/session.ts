export const REVIEWER_SESSION_KEY = "reviewer.session";
export const REVIEWER_IDLE_MS =
  Number(process.env.NEXT_PUBLIC_REVIEWER_IDLE_MINUTES ?? 15) * 60_000;

export type ReviewerStoredSession = {
  token: string;
  expiresAt: number;
};

export function readReviewerSession(): ReviewerStoredSession | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(REVIEWER_SESSION_KEY);
    if (!raw) return null;
    const value = JSON.parse(raw) as ReviewerStoredSession;
    if (!value.token || !Number.isFinite(value.expiresAt) || value.expiresAt <= Date.now()) {
      sessionStorage.removeItem(REVIEWER_SESSION_KEY);
      return null;
    }
    return value;
  } catch {
    sessionStorage.removeItem(REVIEWER_SESSION_KEY);
    return null;
  }
}

export function saveReviewerSession(value: ReviewerStoredSession): void {
  sessionStorage.setItem(REVIEWER_SESSION_KEY, JSON.stringify(value));
}

export function clearReviewerSession(): void {
  if (typeof window !== "undefined") sessionStorage.removeItem(REVIEWER_SESSION_KEY);
}
