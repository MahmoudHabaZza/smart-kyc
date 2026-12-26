import { expect, it } from "vitest";
import { messages } from "@/i18n";
it("keeps all applicant messages free of internal terminology", () => {
  const forbidden = [
    /blacklist/i,
    /government/i,
    /screening/i,
    /watchlist/i,
    /score/i,
    /threshold/i,
    /risk/i,
  ];
  for (const locale of Object.keys(messages) as (keyof typeof messages)[]) {
    for (const [key, value] of Object.entries(messages[locale])) {
      for (const word of forbidden) expect(`${key} ${value}`).not.toMatch(word);
    }
  }
});
