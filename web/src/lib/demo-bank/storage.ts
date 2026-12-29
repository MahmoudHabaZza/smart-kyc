import {
  DEMO_BANK_OUTCOME_HINTS,
  isValidSessionId,
  type DemoBankOutcomeHint,
} from "./types";

const SESSION_KEY = "demoBank.sessionId";
const HINT_KEY = "demoBank.outcomeHint";

export function toOutcomeHint(value: unknown): DemoBankOutcomeHint | null {
  return typeof value === "string" &&
    (DEMO_BANK_OUTCOME_HINTS as readonly string[]).includes(value)
    ? (value as DemoBankOutcomeHint)
    : null;
}

export function saveDemoBankSession(
  sessionId: string,
  outcomeHint?: string | null,
): void {
  if (typeof window === "undefined" || !isValidSessionId(sessionId)) return;
  try {
    window.sessionStorage.setItem(SESSION_KEY, sessionId);
    if (outcomeHint !== undefined) {
      const hint = toOutcomeHint(outcomeHint);
      if (hint) window.sessionStorage.setItem(HINT_KEY, hint);
      else window.sessionStorage.removeItem(HINT_KEY);
    }
  } catch {
    // sessionStorage may be unavailable; current page still works.
  }
}

export function readDemoBankSession(): {
  sessionId: string | null;
  outcomeHint: DemoBankOutcomeHint | null;
} {
  if (typeof window === "undefined") {
    return { sessionId: null, outcomeHint: null };
  }
  try {
    const rawId = window.sessionStorage.getItem(SESSION_KEY);
    return {
      sessionId: isValidSessionId(rawId) ? rawId : null,
      outcomeHint: toOutcomeHint(window.sessionStorage.getItem(HINT_KEY)),
    };
  } catch {
    return { sessionId: null, outcomeHint: null };
  }
}
