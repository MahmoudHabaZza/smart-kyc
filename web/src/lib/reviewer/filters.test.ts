import { describe, expect, it } from "vitest";
import {
  defaultQueueFilters,
  parseQueueFilters,
  serializeQueueFilters,
} from "./filters";

describe("review queue URL filters", () => {
  it("round trips every supported field", () => {
    const filters = {
      ...defaultQueueFilters,
      status: "RESOLVED" as const,
      reason_code: "DATA_MISMATCH",
      origin: "id",
      created_from: "2026-01-01T00:00:00Z",
      created_to: "2026-01-31T23:59:59Z",
      search: "synthetic-reference",
      sort: "age" as const,
      offset: 50,
      limit: 25,
    };
    expect(parseQueueFilters(serializeQueueFilters(filters))).toEqual(filters);
  });

  it("uses safe defaults for unknown values", () => {
    expect(parseQueueFilters("status=OTHER&sort=unsafe&offset=-9&limit=101")).toEqual(
      defaultQueueFilters,
    );
  });
});
