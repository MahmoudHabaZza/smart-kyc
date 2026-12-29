import { expect, test, type Page } from "@playwright/test";

const sessionId = "11111111-1111-4111-8111-111111111111";
const sessionId2 = "22222222-2222-4222-8222-222222222222";

async function expectForbiddenFree(page: Page) {
  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(
    /blacklist|government|\bgov\b|screening|watchlist|score|threshold|risk|\breasons?\b|reason_?code|قائمة\s*سوداء|حكوم\w*|فحص|متابعة|درج(?:ة|ات)|مخاطر|خطر|سبب|سباب/iu,
  );
  expect(text).not.toMatch(/\b[A-Z]{3,}_[A-Z0-9_]+\b/);
}

test("demo bank home starts an application via server route and redirects to verification_url", async ({
  page,
}) => {
  const syntheticUrl = `http://127.0.0.1:3100/client/redeem?token=synthetic-launch-${sessionId}`;
  await page.route("**/api/demo-bank/applications", (route) => {
    expect(route.request().method()).toBe("POST");
    return route.fulfill({
      status: 200,
      json: { verification_url: syntheticUrl, session_id: sessionId },
    });
  });

  await page.goto("/demo-bank");
  await expect(
    page.getByRole("heading", { name: "مرحباً بك في البنك التجريبي" }),
  ).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expectForbiddenFree(page);

  await page.getByRole("button", { name: "English" }).click();
  await expect(
    page.getByRole("heading", { name: "Welcome to Demo Bank" }),
  ).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  await expectForbiddenFree(page);

  await page.getByRole("button", { name: "Open new account" }).click();
  await expect(page).toHaveURL(/\/client\/redeem\?token=/, {
    timeout: 15_000,
  });
  const saved = await page.evaluate(() => ({
    id: sessionStorage.getItem("demoBank.sessionId"),
    all: JSON.stringify(sessionStorage),
  }));
  expect(saved.id).toBe(sessionId);
  expect(saved.all).not.toContain(`synthetic-launch-${sessionId}`);
});

test("verified outcome comes from signed decision, ignores query outcome, shows badge in ar and en", async ({
  page,
}) => {
  await page.route(`**/api/demo-bank/decisions/${sessionId}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        state: "final",
        outcome: "verified",
        signatureVerified: true,
        reason_codes: ["SHOULD_NOT_RENDER"],
      },
    }),
  );

  await page.goto(`/return?session_id=${sessionId}&outcome=rejected`);
  await expect(
    page.getByRole("heading", { name: "حسابك جاهز" }),
  ).toBeVisible();
  await expect(page.getByTestId("signature-badge")).toHaveText(
    "تم التحقق من التوقيع",
  );
  expect(page.url()).not.toContain("session_id");
  expect(page.url()).not.toContain("outcome");
  await expectForbiddenFree(page);

  await page.getByRole("button", { name: "English" }).click();
  await expect(
    page.getByRole("heading", { name: "Your account is ready" }),
  ).toBeVisible();
  await expect(page.getByTestId("signature-badge")).toHaveText(
    "Signature verified",
  );
  await expectForbiddenFree(page);
});

test("verified outcome hides signature badge when mock bank does not report signature verified", async ({
  page,
}) => {
  await page.route(`**/api/demo-bank/decisions/${sessionId2}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        state: "final",
        outcome: "verified",
        signatureVerified: false,
      },
    }),
  );
  await page.goto(`/return?session_id=${sessionId2}`);
  await expect(
    page.getByRole("heading", { name: "حسابك جاهز" }),
  ).toBeVisible();
  await expect(page.getByTestId("signature-badge")).toHaveCount(0);
  await expectForbiddenFree(page);
});

test("rejected outcome is generic only and never shows reason codes even with outcome=verified hint", async ({
  page,
}) => {
  await page.route(`**/api/demo-bank/decisions/${sessionId}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        state: "final",
        outcome: "rejected",
        signatureVerified: true,
        reason_codes: ["BLACKLIST_MATCH"],
        reason: "BLACKLIST_MATCH",
      },
    }),
  );

  await page.goto(`/return?session_id=${sessionId}&outcome=verified`);
  await expect(
    page.getByRole("heading", { name: "تعذّر قبول طلبك" }),
  ).toBeVisible();
  await expect(page.locator("body")).not.toContainText("BLACKLIST");
  await expectForbiddenFree(page);

  await page.getByRole("button", { name: "English" }).click();
  await expect(
    page.getByRole("heading", {
      name: "We could not approve your application",
    }),
  ).toBeVisible();
  await expectForbiddenFree(page);
});

test("pending review allows coming back later, resumes from sessionStorage, then becomes verified", async ({
  page,
}) => {
  let calls = 0;
  await page.route(`**/api/demo-bank/decisions/${sessionId}`, (route) => {
    calls += 1;
    if (calls <= 4) {
      return route.fulfill({
        status: 404,
        json: { detail: "No accepted decision for this session.", state: "pending" },
      });
    }
    return route.fulfill({
      status: 200,
      json: { state: "final", outcome: "verified", signatureVerified: true },
    });
  });

  await page.goto(
    `/return?session_id=${sessionId}&outcome=pending_review`,
  );
  await expect(
    page.getByRole("heading", { name: "طلبك قيد المراجعة" }),
  ).toBeVisible();
  await expectForbiddenFree(page);

  await page.getByRole("link", { name: "العودة لاحقاً" }).click();
  await expect(page).toHaveURL(/\/demo-bank$/);
  await expect(
    page.getByRole("heading", { name: "لديك طلب قيد المعالجة" }),
  ).toBeVisible();
  await expectForbiddenFree(page);

  await page.getByRole("link", { name: "عرض حالة الطلب" }).click();
  await expect(page).toHaveURL(/\/return$/);
  await expect(
    page.getByRole("heading", { name: "طلبك قيد المراجعة" }),
  ).toBeVisible();
  await expectForbiddenFree(page);

  await expect(
    page.getByRole("heading", { name: "حسابك جاهز" }),
  ).toBeVisible({ timeout: 25_000 });
  await expect(page.getByTestId("signature-badge")).toHaveText(
    "تم التحقق من التوقيع",
  );
  expect(calls).toBeGreaterThanOrEqual(5);
  await expectForbiddenFree(page);
});

test("cancelled outcome shows cancelled screen in ar and en with clean copy", async ({
  page,
}) => {
  await page.route(`**/api/demo-bank/decisions/${sessionId2}`, (route) =>
    route.fulfill({
      status: 200,
      json: { state: "final", outcome: "cancelled", signatureVerified: true },
    }),
  );
  await page.goto(`/return?session_id=${sessionId2}&outcome=verified`);
  await expect(
    page.getByRole("heading", { name: "تم إلغاء طلبك" }),
  ).toBeVisible();
  await expectForbiddenFree(page);

  await page.getByRole("button", { name: "English" }).click();
  await expect(
    page.getByRole("heading", { name: "Your request was cancelled" }),
  ).toBeVisible();
  await expectForbiddenFree(page);
});

test("unknown and unavailable states render safe generic screens without leaking upstream text", async ({
  page,
}) => {
  await page.route(`**/api/demo-bank/decisions/${sessionId}`, (route) =>
    route.fulfill({
      status: 200,
      json: {
        state: "unknown",
        outcome: "unknown",
        signatureVerified: false,
        detail: "upstream internal trace reason code",
      },
    }),
  );
  await page.goto(`/return?session_id=${sessionId}`);
  await expect(
    page.getByRole("heading", { name: "لا يمكن تأكيد النتيجة النهائية بعد" }),
  ).toBeVisible();
  await expect(page.locator("body")).not.toContainText("upstream internal trace");
  await expectForbiddenFree(page);

  await page.unroute(`**/api/demo-bank/decisions/${sessionId}`);
  await page.route(`**/api/demo-bank/decisions/${sessionId}`, (route) =>
    route.fulfill({ status: 503, json: { detail: "bank connection refused reason" } }),
  );
  await page.goto(`/return?session_id=${sessionId}`);
  await expect(
    page.getByRole("heading", { name: "تعذّر الاطلاع على النتيجة الآن" }),
  ).toBeVisible({ timeout: 15_000 });
  await expect(page.locator("body")).not.toContainText("connection refused");
  await expectForbiddenFree(page);
});
