import { expect, test } from "@playwright/test";
test("renders friendly no-launch screen and language toggle", async ({
  page,
}) => {
  await page.goto("/client/redeem");
  await expect(page.getByRole("heading")).toBeVisible();
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
});
test("redeems a synthetic launch and advances from consent to personal details", async ({
  page,
}) => {
  let accepted = false;
  const status = () => ({
    session_id: "synthetic-session",
    session_status: accepted ? "consented" : "consent_pending",
    case_status: null,
    current_step: accepted ? "personal_info" : "consent",
    retry_counters_remaining: {},
    expires_at: "2099-01-01T00:00:00Z",
    return_url: "https://bank.example.test/return",
    required_action: "NONE",
    verification_outcome: "NONE",
  });
  await page.route("**/api/platform/client/session/redeem", (route) =>
    route.fulfill({
      json: {
        access_token: "synthetic-client-token",
        token_type: "bearer",
        expires_in: 900,
        session_id: "synthetic-session",
      },
    }),
  );
  await page.route("**/api/platform/client/consent-notice?**", (route) =>
    route.fulfill({
      json: {
        version: "demo-v1",
        language: "en",
        text: "Synthetic privacy notice.",
        content_hash: "synthetic",
      },
    }),
  );
  await page.route("**/api/platform/client/session", (route) =>
    route.fulfill({ json: status() }),
  );
  await page.route("**/api/platform/client/consent", (route) => {
    accepted = true;
    return route.fulfill({
      json: {
        session_id: "synthetic-session",
        decision: "accepted",
        session_status: "consented",
        idempotent: false,
        return_url: "https://bank.example.test/return",
      },
    });
  });
  await page.goto("/client/redeem?token=synthetic-launch-token");
  await page.getByRole("button", { name: "English" }).click();
  await expect(
    page.getByRole("heading", {
      name: "Your information is handled with care",
    }),
  ).toBeVisible();
  await page.getByRole("button", { name: "I agree and continue" }).click();
  await expect(
    page.getByRole("heading", { name: "Your details" }),
  ).toBeVisible();
  await expect(page).not.toHaveURL(/token=/);
});
