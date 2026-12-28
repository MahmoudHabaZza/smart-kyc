import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/client";
import { reviewerErrorMessage } from "./errors";

describe("reviewer error mapping", () => {
  it.each([
    ["REVIEW_TASK_ALREADY_RESOLVED", 409, "alreadyResolved"],
    ["REVIEW_CASE_NOT_ACTIONABLE", 409, "notActionable"],
    ["REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR", 409, "screeningNotClear"],
    ["REVIEW_APPROVAL_RESCREEN_FAILED", 503, "rescreenFailed"],
    ["REVIEW_JUSTIFICATION_REQUIRED", 422, "justificationRequired"],
    ["RATE_LIMITED", 429, "rateLimited"],
    ["UNAUTHORIZED", 401, "sessionExpired"],
    ["NETWORK_ERROR", 0, "networkError"],
  ] as const)("maps %s in both locale catalogs through a stable key", (code, status, key) => {
    expect(reviewerErrorMessage(new ApiError(status, code))).toBe(key);
  });
});
