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
  await page.route(`**/api/platform/review/cases/${caseId}/documents/*/content`, (route) =>
    route.fulfill({ status: 200, contentType: "image/png", body: Buffer.from("89504e470d0a1a0a", "hex") }),
  );
  await page.route("**/api/platform/review/notifications?**", (route) => route.fulfill({ json: { items: [] } }));
  await page.route("**/api/platform/review/notifications/read-all", (route) => route.fulfill({ json: { ok: true } }));
  await page.route("**/api/platform/review/my-decisions?**", (route) => route.fulfill({ json: { items: [], offset: 0, limit: 50 } }));
}

async function login(page: Page) {
  await page.goto("/en/reviewer/login");
  await page.getByLabel("Email address").fill("reviewer@example.test");
  await page.getByLabel("Password").fill("synthetic-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/en\/reviewer$/, { timeout: 15000 });
}

test("reject succeeds", async ({ page }) => {
  await baseRoutes(page);
  await page.route(`**/api/platform/review/cases/${caseId}/reject`, (route) =>
    route.fulfill({ json: { case_id: caseId, status: "rejected", resolution: "rejected", required_action: "NONE", idempotent: false } }),
  );
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Reject" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Justification")).toBeVisible();
  await dialog.getByLabel("Justification").fill("Needs a better selfie");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("heading", { name: "Case details" })).toBeVisible();
});

test("request resubmission offers the group choice", async ({ page }) => {
  await baseRoutes(page);
  await page.route(`**/api/platform/review/cases/${caseId}/request-resubmission`, (route) =>
    route.fulfill({ json: { case_id: caseId, status: "pending_manual_review", required_action: "NONE" } }),
  );
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Request resubmission" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Resubmission group")).toBeVisible();
  await expect(dialog.locator("select")).toHaveValue("id");
  await dialog.getByLabel("Justification").fill("Needs a better ID capture");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("heading", { name: "Case details" })).toBeVisible({ timeout: 5000 });
});

test("409 already resolved shows the mapped message and a refresh action", async ({ page }) => {
  await baseRoutes(page);
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) =>
    route.fulfill({ status: 409, json: { error: { code: "REVIEW_TASK_ALREADY_RESOLVED", message: "Already resolved" } } }),
  );
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Reviewed the evidence");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(dialog.getByText("Another reviewer already acted. Refresh this case.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Refresh case" })).toBeVisible();
});

test("screening-not-clear refusal shows the mapped message and a refresh action", async ({ page }) => {
  await baseRoutes(page);
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) =>
    route.fulfill({ status: 409, json: { error: { code: "REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR", message: "not clear" } } }),
  );
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Reviewed the evidence");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(dialog.getByText("Approval was refused because the re-check was not clear. Review the updated case state.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Refresh case" })).toBeVisible();
});

test("retryable re-screen failure then success", async ({ page }) => {
  await baseRoutes(page);
  let calls = 0;
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) => {
    calls += 1;
    if (calls === 1) {
      return route.fulfill({ status: 503, json: { error: { code: "REVIEW_APPROVAL_RESCREEN_FAILED", message: "recheck failed" } } });
    }
    return route.fulfill({ json: { case_id: caseId, status: "approved", resolution: "approved", required_action: "NONE", idempotent: false } });
  });
  await login(page);
  await page.getByRole("link", { name: "Open case" }).first().click();
  await page.getByRole("heading", { name: "Case details" }).waitFor();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Justification").fill("Reviewed the evidence");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(dialog.getByText("The re-check could not finish. The task remains open; try approval again.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Retry approval" })).toBeVisible();
  await dialog.getByRole("button", { name: "Retry approval" }).click();
  await expect(page.getByRole("heading", { name: "Case details" })).toBeVisible({ timeout: 5000 });
});
