import type { SessionSnapshot } from "@/lib/api/types";
export type Screen =
  | "consent"
  | "personal"
  | "id"
  | "processing"
  | "biometricStart"
  | "selfie"
  | "correction"
  | "idRetry"
  | "selfieRetry"
  | "verified"
  | "rejected"
  | "review"
  | "cancelled"
  | "expired"
  | "unknown";
const steps: Record<string, Screen> = {
  consent: "consent",
  personal_info: "personal",
  id_verification: "id",
  id_verification_in_progress: "processing",
  biometric_start: "biometricStart",
  selfie_capture: "selfie",
  biometric_verification_in_progress: "processing",
  verification_in_progress: "processing",
  pending_manual_review: "review",
  cancelled: "cancelled",
  expired: "expired",
  rejected: "rejected",
};
const sessions = new Set([
  "initiated",
  "consumed",
  "consent_pending",
  "consented",
  "personal_info_submitted",
  "linked_to_case",
  "completed",
  "cancelled_consent_declined",
  "rejected",
  "expired",
]);
const cases = new Set([
  "created",
  "ready_for_id_verification",
  "id_verification_in_progress",
  "resubmission_required",
  "id_verification_passed",
  "biometric_awaiting_selfie",
  "biometric_verification_in_progress",
  "biometric_verification_passed",
  "automated_verification_in_progress",
  "automated_checks_passed",
  "decision_in_progress",
  "pending_manual_review",
  "verified",
  "rejected",
]);
const actions = new Set([
  "UPLOAD_NEW_ID_IMAGE",
  "CORRECT_PERSONAL_DATA",
  "CAPTURE_NEW_SELFIE",
  "START_BIOMETRIC",
  "WAIT",
  "NONE",
]);
const outcomes = new Set([
  "NONE",
  "VERIFIED",
  "VERIFICATION_REJECTED",
  "PENDING_REVIEW",
]);
const currentSteps = new Set([
  "consent",
  "personal_info",
  "id_verification",
  "id_verification_in_progress",
  "biometric_start",
  "selfie_capture",
  "biometric_verification_in_progress",
  "verification_in_progress",
  "pending_manual_review",
  "completed",
  "rejected",
  "cancelled",
  "expired",
]);
export function deriveScreen(s?: SessionSnapshot | null): Screen {
  if (!s) return "unknown";
  if (
    !sessions.has(s.session_status) ||
    !actions.has(s.required_action ?? "NONE") ||
    !outcomes.has(s.verification_outcome ?? "NONE") ||
    !currentSteps.has(s.current_step) ||
    (s.case_status !== null && !cases.has(s.case_status))
  )
    return "unknown";
  if (s.session_status === "expired" || Date.parse(s.expires_at) <= Date.now())
    return "expired";
  if (s.verification_outcome === "VERIFIED") return "verified";
  if (
    s.verification_outcome === "VERIFICATION_REJECTED" ||
    s.session_status === "rejected"
  )
    return "rejected";
  if (
    s.verification_outcome === "PENDING_REVIEW" ||
    s.case_status === "pending_manual_review"
  )
    return "review";
  if (s.session_status === "cancelled_consent_declined") return "cancelled";
  if (s.required_action === "CORRECT_PERSONAL_DATA") return "correction";
  if (s.required_action === "UPLOAD_NEW_ID_IMAGE") return "idRetry";
  if (s.required_action === "CAPTURE_NEW_SELFIE") return "selfieRetry";
  if (
    s.current_step === "biometric_start" ||
    s.required_action === "START_BIOMETRIC"
  )
    return "biometricStart";
  if (s.required_action === "WAIT") return "processing";
  return steps[s.current_step] ?? "unknown";
}
