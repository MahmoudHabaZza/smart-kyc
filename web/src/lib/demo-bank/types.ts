export type DemoBankFinalOutcome = "verified" | "rejected" | "cancelled";
export type DemoBankOutcomeHint =
  | "verified"
  | "rejected"
  | "pending_review"
  | "cancelled";

export type DemoBankDecisionPayload =
  | {
      state: "final";
      outcome: DemoBankFinalOutcome;
      signatureVerified: boolean;
    }
  | { state: "unknown"; outcome: "unknown"; signatureVerified: boolean }
  | { state: "pending" }
  | { state: "unavailable" };

export const DEMO_BANK_OUTCOME_HINTS: readonly DemoBankOutcomeHint[] = [
  "verified",
  "rejected",
  "pending_review",
  "cancelled",
];

export const SESSION_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/;

export function isValidSessionId(value: unknown): value is string {
  return typeof value === "string" && SESSION_ID_PATTERN.test(value);
}

export function isHttpUrl(value: unknown): value is string {
  if (typeof value !== "string" || !value) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}
