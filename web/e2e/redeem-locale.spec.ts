import { expect, test, type Page } from "@playwright/test";

const forbidden =
  /blacklist|government|\bgov\b|screening|watchlist|score|threshold|risk|قائمة\s*سوداء|حكوم\w*|فحص|متابعة|درج(?:ة|ات)|عتبة|مخاطر|خطر/i;

async function checkLocale(page: Page, lang: string, dir: string) {
  await expect(page.locator("html")).toHaveAttribute("lang", lang);
  await expect(page.locator("html")).toHaveAttribute("dir", dir);
  expect(await page.locator("body").innerText()).not.toMatch(forbidden);
}

async function checkNoToken(browser: import("@playwright/test").Browser, locale: string | undefined, lang: string, dir: string) {
  const context = await browser.newContext(locale ? { locale } : {});
  const page = await context.newPage();
  await page.goto("/client/redeem");
  await expect(page.getByRole("heading")).toBeVisible();
  await checkLocale(page, lang, dir);
  await context.close();
}

test("redeem no-token screen renders in Arabic RTL (default and browser choice)", async ({
  browser,
}) => {
  await checkNoToken(browser, undefined, "ar", "rtl");
  await checkNoToken(browser, "ar-EG", "ar", "rtl");
});

test("redeem no-token screen renders in English LTR via persisted choice", async ({
  browser,
}) => {
  const context = await browser.newContext();
  await context.addInitScript(() => sessionStorage.setItem("locale", "en"));
  const page = await context.newPage();
  await page.goto("/client/redeem");
  await expect(page.getByRole("heading")).toBeVisible();
  await checkLocale(page, "en", "ltr");
  await context.close();
});

test("used or expired launch screen renders in persisted Arabic RTL and English LTR without forbidden words", async ({
  browser,
}) => {
  for (const [saved, lang, dir, title] of [
    ["ar", "ar", "rtl", "انتهت صلاحية الجلسة"],
    ["en", "en", "ltr", "This session has expired"],
  ] as const) {
    const context = await browser.newContext();
    await context.addInitScript((locale) => sessionStorage.setItem("locale", locale), saved);
    const page = await context.newPage();
    await page.route("**/api/platform/client/session/redeem", (route) =>
      route.fulfill({
        status: 409,
        json: { error: { code: "SESSION_CONSUMED", message: "The launch token cannot be redeemed." } },
      }),
    );
    await page.goto("/client/redeem?token=synthetic-used-token");
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page).not.toHaveURL(/token=/);
    await checkLocale(page, lang, dir);
    await context.close();
  }
});
