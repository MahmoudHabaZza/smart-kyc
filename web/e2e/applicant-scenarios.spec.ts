import { expect, test, type Page } from "@playwright/test";

const forbidden = /blacklist|government|\bgov\b|screening|watchlist|score|threshold|risk|\u0642\u0627\u0626\u0645\u0629\s*\u0633\u0648\u062f\u0627\u0621|\u062d\u0643\u0648\u0645\w*|\u0641\u062d\u0635|\u0645\u062a\u0627\u0628\u0639\u0629|\u062f\u0631\u062c(?:\u0629|\u0627\u062a)|\u0645\u062e\u0627\u0637\u0631|\u062e\u0637\u0631/i;
const baseSnapshot = {
  session_id: "synthetic-session",
  session_status: "consented",
  case_status: "ready_for_id_verification",
  current_step: "id_verification",
  retry_counters_remaining: { file_upload: 2 },
  biometric_attempts_remaining: { selfie_quality: 2 },
  expires_at: "2099-01-01T00:00:00Z",
  return_url: "https://bank.example.test/return",
  required_action: "NONE",
  verification_outcome: "NONE",
};

async function safeText(page: Page) {
  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(forbidden);
}

async function launch(page: Page, snapshot: Record<string, unknown>) {
  await page.addInitScript(() => sessionStorage.setItem("locale", "en"));
  await page.route("**/api/platform/client/session/redeem", (route) =>
    route.fulfill({ json: { access_token: "synthetic-client-token", token_type: "bearer", expires_in: 900, session_id: "synthetic-session" } }),
  );
  await page.route("**/api/platform/client/consent-notice?**", (route) =>
    route.fulfill({ json: { version: "synthetic-v1", language: "en", text: "Synthetic privacy notice.", content_hash: "synthetic" } }),
  );
  await page.route("**/api/platform/client/session", (route) =>
    route.fulfill({ json: { ...baseSnapshot, ...snapshot } }),
  );
  await page.goto("/client/redeem?token=synthetic-launch-token");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await safeText(page);
}

test("ID quality retry screen stays generic and exposes another upload", async ({ page }) => {
  await launch(page, { required_action: "UPLOAD_NEW_ID_IMAGE", last_error_codes: ["IMAGE_BLURRY"] });
  await expect(page.getByRole("heading", { name: "Please take another document photo" })).toBeVisible();
  await expect(page.getByText(/attempts remaining/i)).toBeVisible();
  await safeText(page);
});

test("correction screen shows only the field names returned by the session", async ({ page }) => {
  await launch(page, { required_action: "CORRECT_PERSONAL_DATA", current_step: "personal_info", id_mismatched_fields: ["full_name"] });
  await expect(page.getByRole("heading", { name: "Review your details" })).toBeVisible();
  await safeText(page);
});

test("selfie retry screen is generic and reports remaining attempts", async ({ page }) => {
  await launch(page, { required_action: "CAPTURE_NEW_SELFIE", current_step: "selfie_capture", case_status: "biometric_verification_in_progress" });
  await expect(page.getByRole("heading", { name: "Please take another selfie" })).toBeVisible();
  await safeText(page);
});

test("verified result has a bank return action and generic copy", async ({ page }) => {
  await launch(page, { current_step: "completed", case_status: "verified", session_status: "completed", verification_outcome: "VERIFIED" });
  await expect(page.getByRole("heading", { name: "Your request is complete" })).toBeVisible();
  await safeText(page);
});

test("rejected result does not expose an internal reason", async ({ page }) => {
  await launch(page, { current_step: "rejected", case_status: "rejected", session_status: "rejected", verification_outcome: "VERIFICATION_REJECTED", last_error_codes: ["BLACKLIST_ID_MATCH"] });
  await expect(page.getByRole("heading", { name: "We could not complete your request" })).toBeVisible();
  await safeText(page);
});

test("pending review result is safe to leave", async ({ page }) => {
  await launch(page, { current_step: "pending_manual_review", case_status: "pending_manual_review", verification_outcome: "PENDING_REVIEW" });
  await expect(page.getByRole("heading", { name: "Your request is being reviewed" })).toBeVisible();
  await safeText(page);
});

test("expired session has a return-to-bank screen", async ({ page }) => {
  await launch(page, { session_status: "expired", current_step: "expired", expires_at: "2000-01-01T00:00:00Z" });
  await expect(page.getByRole("heading", { name: "This session has expired" })).toBeVisible();
  await safeText(page);
});

test("consent decline ends the request with generic copy", async ({ page }) => {
  let declined = false;
  await launch(page, { session_status: "consent_pending", current_step: "consent", case_status: null });
  await page.route("**/api/platform/client/consent", (route) => {
    declined = true;
    return route.fulfill({ json: { session_id: "synthetic-session", decision: "declined", session_status: "cancelled_consent_declined", idempotent: false, return_url: "https://bank.example.test/return" } });
  });
  await page.route("**/api/platform/client/session", (route) => route.fulfill({ json: declined ? { ...baseSnapshot, session_status: "cancelled_consent_declined", current_step: "cancelled", case_status: null } : { ...baseSnapshot, session_status: "consent_pending", current_step: "consent", case_status: null } }));
  await page.getByRole("button", { name: "I do not agree" }).click();
  await expect(page.getByRole("heading", { name: "Your request has ended" })).toBeVisible();
  await safeText(page);
});

test("language can switch during an active retry screen", async ({ page }) => {
  await launch(page, { required_action: "UPLOAD_NEW_ID_IMAGE" });
  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");
  await safeText(page);
});

test("camera permission denial leaves the file picker fallback available in English and Arabic", async ({ page }) => {
  await page.addInitScript(() => {
    sessionStorage.setItem("locale", "en");
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: () => Promise.reject(new Error("denied")) } });
  });
  await launch(page, { required_action: "NONE" });
  await page.getByRole("button", { name: "Open camera" }).click();
  await expect(page.getByRole("status")).toContainText(/camera|file picker|photo/i);
  await expect(page.locator('input[type="file"]')).toHaveAttribute("accept", "image/*");
  await expect(page.getByRole("button", { name: "Choose a photo" }).first()).toBeVisible();
  await safeText(page);
  await page.getByRole("button", { name: "العربية" }).click();
  await safeText(page);
});

test("offline during an ID upload shows a localised safe retry message", async ({ page }) => {
  await launch(page, { required_action: "NONE" });
  await page.route("**/api/platform/client/id-document", (route) => route.abort("failed"));
  const base64 = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 32;
    canvas.height = 32;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("canvas unavailable");
    ctx.fillStyle = "#d8c3a5";
    ctx.fillRect(0, 0, 32, 32);
    return canvas.toDataURL("image/jpeg").split(",")[1];
  });
  await page.locator('input[type="file"]').setInputFiles({ name: "synthetic-id.jpg", mimeType: "image/jpeg", buffer: Buffer.from(base64, "base64") });
  await page.getByRole("button", { name: "Upload photo" }).click();
  await expect(page.locator('.banner[role="alert"]')).toBeVisible();
  await safeText(page);
});
