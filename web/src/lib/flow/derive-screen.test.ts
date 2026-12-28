import { describe, expect, it } from "vitest";
import { deriveScreen } from "./derive-screen";
import type { SessionSnapshot } from "@/lib/api/types";
const base: SessionSnapshot = {
  session_id: "synthetic",
  session_status: "consented",
  case_status: null,
  current_step: "consent",
  retry_counters_remaining: {},
  expires_at: "2099-01-01T00:00:00Z",
  return_url: null,
  required_action: "NONE",
  verification_outcome: "NONE",
};
describe("deriveScreen documented table", () => {
  const rows: [Partial<SessionSnapshot>, string][] = [
    [{ current_step: "consent" }, "consent"],
    [
      { session_status: "consumed", current_step: "consent", case_status: null },
      "consent",
    ],
    [{ current_step: "personal_info" }, "personal"],
    [{ current_step: "id_verification" }, "id"],
    [{ current_step: "id_verification_in_progress" }, "processing"],
    [
      {
        session_status: "linked_to_case",
        case_status: "id_verification_passed",
        current_step: "biometric_start",
        required_action: "WAIT",
        verification_outcome: "NONE",
      },
      "biometricStart",
    ],
    [{ current_step: "biometric_start" }, "biometricStart"],
    [{ required_action: "START_BIOMETRIC" }, "biometricStart"],
    [{ current_step: "selfie_capture" }, "selfie"],
    [{ current_step: "biometric_verification_in_progress" }, "processing"],
    [{ current_step: "verification_in_progress" }, "processing"],
    [{ current_step: "pending_manual_review" }, "review"],
    [
      { current_step: "completed", verification_outcome: "VERIFIED" },
      "verified",
    ],
    [{ current_step: "completed" }, "unknown"],
    [{ current_step: "cancelled" }, "cancelled"],
    [{ current_step: "expired" }, "expired"],
    [
      {
        current_step: "rejected",
        verification_outcome: "VERIFICATION_REJECTED",
      },
      "rejected",
    ],
    [{ session_status: "cancelled_consent_declined" }, "cancelled"],
    [{ session_status: "expired" }, "expired"],
    [{ required_action: "UPLOAD_NEW_ID_IMAGE" }, "idRetry"],
    [{ required_action: "CORRECT_PERSONAL_DATA" }, "correction"],
    [{ required_action: "CAPTURE_NEW_SELFIE" }, "selfieRetry"],
    [{ required_action: "WAIT" }, "processing"],
    [{ verification_outcome: "PENDING_REVIEW" }, "review"],
    [{ current_step: "alien-step" }, "unknown"],
    [{ required_action: "alien-action" }, "unknown"],
    [{ verification_outcome: "ALIEN" }, "unknown"],
    [{ session_status: "alien" }, "unknown"],
  ];
  rows.forEach(([update, expected]) =>
    it(`${JSON.stringify(update)} => ${expected}`, () =>
      expect(deriveScreen({ ...base, ...update })).toBe(expected)),
  );
  it("covers the full documented field cartesian product safely", () => {
    const sessions = [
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
    ];
    const cases = [
      null,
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
    ];
    const currents = [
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
    ];
    const required = [
      "UPLOAD_NEW_ID_IMAGE",
      "CORRECT_PERSONAL_DATA",
      "CAPTURE_NEW_SELFIE",
      "START_BIOMETRIC",
      "WAIT",
      "NONE",
    ];
    const outcomes = [
      "NONE",
      "VERIFIED",
      "VERIFICATION_REJECTED",
      "PENDING_REVIEW",
    ];
    const screens = new Set([
      "consent",
      "personal",
      "id",
      "processing",
      "biometricStart",
      "selfie",
      "correction",
      "idRetry",
      "selfieRetry",
      "verified",
      "rejected",
      "review",
      "cancelled",
      "expired",
      "unknown",
    ]);
    for (const session_status of sessions)
      for (const case_status of cases)
        for (const current_step of currents)
          for (const required_action of required)
            for (const verification_outcome of outcomes)
              expect(
                screens.has(
                  deriveScreen({
                    ...base,
                    session_status,
                    case_status,
                    current_step,
                    required_action,
                    verification_outcome,
                  }),
                ),
              ).toBe(true);
  });
  it("safe screen for missing snapshot", () =>
    expect(deriveScreen(null)).toBe("unknown"));
});
