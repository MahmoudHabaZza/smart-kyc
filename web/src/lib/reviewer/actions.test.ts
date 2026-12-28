import { describe, expect, it } from "vitest";
import { mapAllowedActions, validateJustification } from "./actions";

describe("review action helpers", () => {
  it("enables only actions returned by the API", () => {
    expect(
      mapAllowedActions(["reject", "request_resubmission", "unknown", "approve"]),
    ).toEqual(["reject", "request_resubmission", "approve"]);
    expect(mapAllowedActions(undefined)).toEqual([]);
  });

  it("validates the API justification bounds", () => {
    expect(validateJustification("short")).toBe("short");
    expect(validateJustification("1234567890")).toBeNull();
    expect(validateJustification("x".repeat(1001))).toBe("long");
  });
});
