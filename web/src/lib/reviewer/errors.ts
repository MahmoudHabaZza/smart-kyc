import { ApiError } from "@/lib/api/client";

export type ReviewerErrorMessage =
  | "alreadyResolved"
  | "notActionable"
  | "screeningNotClear"
  | "rescreenFailed"
  | "justificationRequired"
  | "rateLimited"
  | "sessionExpired"
  | "networkError"
  | "genericError";

export function reviewerErrorMessage(error: unknown): ReviewerErrorMessage {
  if (error instanceof ApiError) {
    if (error.code === "REVIEW_TASK_ALREADY_RESOLVED") return "alreadyResolved";
    if (error.code === "REVIEW_CASE_NOT_ACTIONABLE") return "notActionable";
    if (error.code === "REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR")
      return "screeningNotClear";
    if (error.code === "REVIEW_APPROVAL_RESCREEN_FAILED") return "rescreenFailed";
    if (error.code === "REVIEW_JUSTIFICATION_REQUIRED")
      return "justificationRequired";
    if (error.status === 429) return "rateLimited";
    if (error.status === 401) return "sessionExpired";
    if (error.status === 0) return "networkError";
  }
  return "genericError";
}
