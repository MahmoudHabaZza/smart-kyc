import { expect, test, type Page } from "@playwright/test";

const reviewerToken = "synthetic-reviewer-token";
const caseId = "11111111-1111-4111-8111-111111111111";

const queueItem = {
  case_id: caseId,
  client_reference: "SYNTH-REF-001",
  national_id: "3000******0011",
  origin: "automated",
  reason_codes: [{ code: "DATA_MISMATCH", text: "Submitted details do not match the document." }],
  age_seconds: 3660,
  created_at: "2026-01-01T10:00:00Z",
};

const caseDetail = {
  case_id: caseId,
  client_reference: "SYNTH-REF-001",
  status: "PENDING_MANUAL_REVIEW",
  comparison: {},
  timeline: [],
  score_evaluation: { outcome: "manual_review", overall_score: 0.72, component_scores: {}, normalized_weights: {}, thresholds: {}, reason_codes: [] },
  internal_gates: { blacklist_status: "clear", government_status: "clear", reason_codes: [], decision_reason_codes: [] },
  risk_indicators: [],
  documents: [],
  task: { id: "task-1", status: "OPEN", origin: "automated", reason_codes: [{ code: "DATA_MISMATCH", text: "x" }], resolution: null },
  allowed_actions: ["approve", "reject", "request_resubmission"],
};

async function baseRoutes(page: Page) {
  await page.route("**/api/platform/auth/login", (route) =>
    route.fulfill({ json: { access_token: reviewerToken, token_type: "bearer", expires_in: 1800 } }),
  );
  await page.route("**/api/platform/auth/me", (route) =>
    route.fulfill({ json: { id: "rev-1", email: "reviewer@example.test", full_name: "Synthetic Reviewer", role: "bank_reviewer", bank_id: "bank-1", is_active: true } }),
  );
  await page.route("**/api/platform/review/cases?**", (route) => route.fulfill({ json: { items: [queueItem], offset: 0, limit: 50 } }));
  await page.route(`**/api/platform/review/cases/${caseId}`, (route) => route.fulfill({ json: caseDetail }));
  await page.route("**/api/platform/review/notifications?**", (route) => route.fulfill({ json: { items: [] } }));
  await page.route("**/api/platform/review/notifications/read-all", (route) => route.fulfill({ json: { ok: true } }));
}

async function login(page: Page) {
  await page.goto("/en/reviewer/login");
  await page.getByLabel("Email address").fill("reviewer@example.test");
  await page.getByLabel("Password").fill("synthetic-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/en\/reviewer$/, { timeout: 15000 });
}

test("401 expiry on an action returns to login and back to the same case after re-login", async ({ page }) => {
  await baseRoutes(page);
  let expiredOnce = false;
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) => {
    if (!expiredOnce) {
      expiredOnce = true;
      return route.fulfill({ status: 401, json: { error: { code: "UNAUTHORIZED", message: "Token expired" } } });
    }
    return route.fulfill({ json: { case_id: caseId, status: "verified", resolution: "approved", required_action: "NONE", idempotent: false } });
  });
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await expect(page).toHaveURL(new RegExp(`/en/reviewer/cases/${caseId}$`));
  await page.getByRole("heading", { name: "Case details" }).waitFor();

  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Reviewed the synthetic evidence");
  await dialog.getByRole("button", { name: "Confirm" }).click();

  await expect(page).toHaveURL(/\/en\/reviewer\/login\?returnTo=.*expired=1/, { timeout: 10000 });
  const url = new URL(page.url());
  expect(url.searchParams.get("returnTo")).toBe(`/en/reviewer/cases/${caseId}`);
  expect(url.searchParams.get("expired")).toBe("1");
  await expect(page.getByText("Your session expired. Sign in again to continue.")).toBeVisible();

  await page.getByLabel("Email address").fill("reviewer@example.test");
  await page.getByLabel("Password").fill("synthetic-password");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL(new RegExp(`/en/reviewer/cases/${caseId}$`), { timeout: 15000 });
  await expect(page.getByRole("heading", { name: "Case details" })).toBeVisible();
});

test("rapid double click on action dialog Confirm sends only one request", async ({ page }) => {
  await baseRoutes(page);
  let approveCalls = 0;
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, async (route) => {
    approveCalls += 1;
    await new Promise((resolve) => setTimeout(resolve, 300));
    await route.fulfill({ json: { case_id: caseId, status: "verified", resolution: "approved", required_action: "NONE", idempotent: false } });
  });
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Reviewed the synthetic evidence");
  const confirm = dialog.getByRole("button", { name: "Confirm" });
  await confirm.dblclick();
  await expect(page.getByRole("dialog")).toHaveCount(0, { timeout: 10000 });
  await expect(page.getByText("The action was recorded. The queue has been refreshed.")).toBeVisible();
  expect(approveCalls).toBe(1);
});

test("justification bounds 10 to 1000 show localized messages and gate Confirm", async ({ page }) => {
  await baseRoutes(page);
  let approveCalls = 0;
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) => {
    approveCalls += 1;
    return route.fulfill({ json: { case_id: caseId, status: "verified", resolution: "approved", required_action: "NONE", idempotent: false } });
  });
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  const textarea = dialog.getByLabel("Justification");
  const confirm = dialog.getByRole("button", { name: "Confirm" });

  await textarea.fill("123456789");
  await expect(dialog.getByTestId("justification-bounds-hint")).toHaveText("Enter at least 10 characters.");
  await expect(confirm).toBeDisabled();

  await textarea.fill("x".repeat(1001));
  await expect(dialog.getByTestId("justification-bounds-hint")).toHaveText("Use no more than 1000 characters.");
  await expect(confirm).toBeDisabled();

  await dialog.getByRole("button", { name: "Cancel" }).click();

  await page.evaluate((token) => {
    sessionStorage.setItem("reviewer.session", JSON.stringify({ token, expiresAt: Date.now() + 3600_000 }));
    sessionStorage.setItem("locale", "ar");
  }, reviewerToken);
  await page.goto(`/ar/reviewer/cases/${caseId}`);
  await page.getByRole("button", { name: "موافقة", exact: true }).first().click();
  const arDialog = page.getByRole("dialog");
  const arTextarea = arDialog.getByLabel("المبرر");
  await arTextarea.fill("قصير");
  await expect(arDialog.getByTestId("justification-bounds-hint")).toHaveText("اكتب ١٠ أحرف على الأقل.");
  await expect(arDialog.getByRole("button", { name: "تأكيد", exact: true })).toBeDisabled();

  await arTextarea.fill("م".repeat(10));
  await expect(arDialog.getByTestId("justification-bounds-hint")).toHaveCount(0);
  await expect(arDialog.getByRole("button", { name: "تأكيد", exact: true })).toBeEnabled();
  expect(approveCalls).toBe(0);
});

test("network error on an action shows localized message and succeeds on retry", async ({ page }) => {
  await baseRoutes(page);
  let attempts = 0;
  await page.route(`**/api/platform/review/cases/${caseId}/reject`, async (route) => {
    attempts += 1;
    if (attempts === 1) return route.abort("failed");
    return route.fulfill({ json: { case_id: caseId, status: "rejected", resolution: "rejected", required_action: "NONE", idempotent: false } });
  });
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Reject" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Document appears inconsistent");
  await dialog.getByRole("button", { name: "Confirm" }).click();

  await expect(dialog.getByText("The request could not reach the platform. Check your connection and retry.")).toBeVisible();
  await dialog.getByRole("button", { name: "Try again" }).click();

  await expect(page.getByRole("dialog")).toHaveCount(0, { timeout: 10000 });
  await expect(page.getByText("The action was recorded. The queue has been refreshed.")).toBeVisible();
  expect(attempts).toBe(2);
});
