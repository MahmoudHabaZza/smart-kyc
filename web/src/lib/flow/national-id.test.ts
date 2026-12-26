import { expect, it, describe } from "vitest";
import { normalizeDigits, validateNationalId } from "./national-id";
describe("national ID vectors", () => {
  it("normalizes Arabic and Persian decimal digits", () => {
    expect(normalizeDigits("٣٠٠٠١٠١٠١٠٠٠١١")).toBe("30001010100011");
    expect(normalizeDigits("۳۰۰۰۱۰۱۰۱۰۰۰۱۱")).toBe("30001010100011");
  });
  it("accepts matching synthetic vector", () =>
    expect(
      validateNationalId(
        "30001010100011",
        "2000-01-01",
        "male",
        new Date("2026-01-01"),
      ),
    ).toBeNull());
  it("enforces the documented default minimum age", () =>
    expect(
      validateNationalId(
        "31001010100011",
        "2010-01-01",
        "male",
        new Date("2026-01-01"),
      ),
    ).toBe("age"));
  it.each([
    ["x", "2000-01-01", "male", "length"],
    ["3000101010001x", "2000-01-01", "male", "digits"],
    ["10001010100011", "1900-01-01", "male", "century"],
    ["30002320100011", "2000-02-31", "male", "date"],
    ["30001019900011", "2000-01-01", "male", "governorate"],
    ["30001010100011", "2000-01-02", "male", "dob"],
    ["30001010100022", "2000-01-01", "male", "gender"],
  ] as const)("rejects invalid vector", (id, dob, gender, issue) =>
    expect(validateNationalId(id, dob, gender, new Date("2026-01-01"))).toBe(
      issue,
    ),
  );
});
