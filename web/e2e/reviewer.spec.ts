import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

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
  comparison: {
    full_name: { submitted: "Synthetic Person", ocr: "Synthetic Person", match: true, similarity: 1, mismatch: false },
    date_of_birth: { submitted: "2000-01-01", ocr: "2000-01-01", match: true, similarity: 1, mismatch: false },
    gender: { submitted: "male", ocr: "male", match: true, similarity: 1, mismatch: false },
    address: { submitted: "1 Example Street", ocr: "1 Example Street", match: true, similarity: 1, mismatch: false },
    national_id: { submitted: "30001010100011", ocr: "30001010100011", match: true, similarity: 1, mismatch: false },
  },
  timeline: [
    {
      stage: "face_match",
      status: "review_required",
      score: 0.72,
      indicators: { reason: "ambiguous" },
      attempt_number: 1,
      provider: "synthetic",
      started_at: "2026-01-01T10:00:00Z",
      completed_at: "2026-01-01T10:01:00Z",
    },
  ],
  score_evaluation: {
    outcome: "manual_review",
    overall_score: 0.72,
    component_scores: { id: 0.9, biometric: 0.72 },
    normalized_weights: { id: 0.5, biometric: 0.5 },
    thresholds: { pass: 0.85, review: 0.6 },
    reason_codes: ["FACE_MATCH_AMBIGUOUS"],
  },
  internal_gates: {
    blacklist_status: "clear",
    government_status: "clear",
    reason_codes: [],
    decision_reason_codes: ["DATA_MISMATCH"],
  },
  risk_indicators: [],
  documents: [
    { id: "doc-id-1", kind: "id_front", version: 1, created_at: "2026-01-01T10:00:00Z" },
    { id: "doc-selfie-1", kind: "selfie", version: 1, created_at: "2026-01-01T10:01:00Z" },
  ],
  task: {
    id: "task-1",
    status: "OPEN",
    origin: "automated",
    reason_codes: caseDetailReasonCodes(),
    resolution: null,
  },
  allowed_actions: ["approve", "reject", "request_resubmission"],
};

function caseDetailReasonCodes() {
  return [{ code: "DATA_MISMATCH", text: "Submitted details do not match the document." }];
}

async function mockReviewerApi(page: Page) {
  let approved = false;
  await page.route("**/api/platform/auth/login", (route) =>
    route.fulfill({ json: { access_token: reviewerToken, token_type: "bearer", expires_in: 1800 } }),
  );
  await page.route("**/api/platform/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "rev-1",
        email: "reviewer@example.test",
        full_name: "Synthetic Reviewer",
        role: "bank_reviewer",
        bank_id: "bank-1",
        is_active: true,
      },
    }),
  );
  await page.route("**/api/platform/review/cases?**", (route) => {
    const url = new URL(route.request().url());
    const status = (url.searchParams.get("status") ?? "OPEN") as "OPEN" | "RESOLVED";
    const items = approved && status === "OPEN" ? [] : [queueItem];
    return route.fulfill({ json: { items: status === "OPEN" ? items : [], offset: 0, limit: 50 } });
  });
  await page.route(`**/api/platform/review/cases/${caseId}/approve`, (route) => {
    approved = true;
    return route.fulfill({
      json: {
        case_id: caseId,
        status: "approved",
        resolution: "approved",
        required_action: "NONE",
        idempotent: false,
      },
    });
  });
  await page.route(`**/api/platform/review/cases/${caseId}/documents/*/content`, (route) =>
    route.fulfill({ status: 200, contentType: "image/png", body: Buffer.from("89504e470d0a1a0a", "hex") }),
  );
  await page.route(`**/api/platform/review/cases/${caseId}`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    return route.fulfill({ json: caseDetail });
  });
  await page.route("**/api/platform/review/notifications?**", (route) =>
    route.fulfill({ json: { items: [] } }),
  );
  await page.route("**/api/platform/review/notifications/read-all", (route) =>
    route.fulfill({ json: { ok: true } }),
  );
  await page.route("**/api/platform/review/my-decisions?**", (route) =>
    route.fulfill({ json: { items: [], offset: 0, limit: 50 } }),
  );
}

async function login(page: Page) {
  await page.goto("/en/reviewer/login");
  await page.getByLabel("Email address").fill("reviewer@example.test");
  await page.getByLabel("Password").fill("synthetic-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/en\/reviewer$/, { timeout: 15_000 });
  await expect(page.getByRole("heading", { name: "Cases awaiting review" })).toBeVisible({ timeout: 15_000 });
}

test("reviewer can login, view queue, open case, and approve with justification", async ({ page }) => {
  await mockReviewerApi(page);
  await login(page);

  const queueAxe = await new AxeBuilder({ page }).include("main").analyze();
  expect(queueAxe.violations).toEqual([]);

  await page.getByRole("link", { name: "Open case" }).first().click();
  await expect(page.getByRole("heading", { name: "Case details" })).toBeVisible();
  await expect(page.getByText("Synthetic Person").first()).toBeVisible();

  const detailAxe = await new AxeBuilder({ page }).include("main").analyze();
  expect(detailAxe.violations).toEqual([]);

  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: /Confirm action/ })).toBeVisible();
  await expect(dialog.getByLabel("Justification")).toBeVisible();
  await expect(dialog.getByText(/do not paste national ids or other personal data/i)).toBeVisible();
  await dialog.getByLabel("Justification").fill("Reviewed the synthetic evidence and approved.");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("heading", { name: "Cases awaiting review" })).toBeVisible();
});

test("reviewer login shows safe error on invalid credentials", async ({ page }) => {
  await page.route("**/api/platform/auth/login", (route) =>
    route.fulfill({ status: 401, json: { error: { code: "INVALID_CREDENTIALS", message: "Invalid credentials" } } }),
  );
  await page.goto("/en/reviewer/login");
  await page.getByLabel("Email address").fill("reviewer@example.test");
  await page.getByLabel("Password").fill("wrong-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator(".reviewer-alert[role='alert']")).toContainText("could not sign you in");
});
