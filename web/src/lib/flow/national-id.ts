export function normalizeDigits(value: string): string {
  return value
    .normalize("NFKC")
    .trim()
    .replace(/[٠-٩۰-۹]/g, (digit) =>
      String(
        digit.codePointAt(0)! % 0x660 < 10
          ? digit.codePointAt(0)! - 0x660
          : digit.codePointAt(0)! - 0x6f0,
      ),
    );
}
export type IdIssue =
  | "length"
  | "digits"
  | "century"
  | "date"
  | "future"
  | "governorate"
  | "dob"
  | "gender"
  | "age";
export function validateNationalId(
  raw: string,
  dob: string,
  gender: string,
  today = new Date(),
): IdIssue | null {
  const id = normalizeDigits(raw);
  if (id.length !== 14) return "length";
  if (!/^\d{14}$/.test(id)) return "digits";
  if (id[0] !== "2" && id[0] !== "3") return "century";
  const year = Number(id.slice(1, 3)) + (id[0] === "2" ? 1900 : 2000);
  const date = new Date(
    Date.UTC(year, Number(id.slice(3, 5)) - 1, Number(id.slice(5, 7))),
  );
  if (
    date.getUTCFullYear() !== year ||
    date.getUTCMonth() !== Number(id.slice(3, 5)) - 1 ||
    date.getUTCDate() !== Number(id.slice(5, 7))
  )
    return "date";
  if (
    date >
    new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()))
  )
    return "future";
  if (!(
    [...Array(25)].some(
      (_, i) => id.slice(7, 9) === String(i + 1).padStart(2, "0"),
    ) || id.slice(7, 9) === "88"
  ))
    return "governorate";
  if (dob && date.toISOString().slice(0, 10) !== dob) return "dob";
  if ((Number(id[12]) % 2 ? "male" : "female") !== gender) return "gender";
  let age = today.getFullYear() - year;
  if (
    today.getMonth() < date.getUTCMonth() ||
    (today.getMonth() === date.getUTCMonth() &&
      today.getDate() < date.getUTCDate())
  )
    age--;
  if (age < 18) return "age";
  return null;
}
