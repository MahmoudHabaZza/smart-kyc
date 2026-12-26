import { expect, it } from "vitest";
import { errorKey } from "./errors";
it("maps stable failures without exposing server text", () => {
  expect(errorKey("RATE_LIMITED", 429)).toBe("rate");
  expect(errorKey("UNAUTHORIZED", 401)).toBe("expired");
  expect(errorKey("SERVICE_UNAVAILABLE", 503)).toBe("offline");
  expect(errorKey("UNKNOWN_PRIVATE_DETAIL", 400)).toBe("generic");
});
