import { expect, test, type Page } from "@playwright/test";

const forbidden =
  /blacklist|government|\bgov\b|screening|watchlist|score|threshold|risk|فحص|متابعة|درج(?:ة|ات)|عتبة|مخاطر|خطر/i;

const base = {
  session_id: "synthetic-session",
  session_status: "linked_to_case" as string,
  case_status: "ready_for_id_verification" as string | null,
  current_step: "id_verification",
  retry_counters_remaining: {} as Record<string, number>,
  biometric_attempts_remaining: { selfie_quality: 3 } as Record<string, number>,
  expires_at: "2099-01-01T00:00:00Z",
  return_url: "https://bank.example.test/return",
  required_action: "UPLOAD_NEW_ID_IMAGE",
  verification_outcome: "NONE",
};

type State = Partial<typeof base>;

async function mockApi(page: Page, initial: State) {
  let state: State = { ...base, ...initial };
  let startCalls = 0;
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
        version: "synthetic-v1",
        language: "en",
        text: "Synthetic privacy notice.",
        content_hash: "synthetic",
      },
    }),
  );
  await page.route("**/api/platform/client/consent", (route) => {
    state = { current_step: "personal_info", session_status: "consented", required_action: "NONE" };
    return route.fulfill({ json: { decision: "accepted", session_status: "consented" } });
  });
  await page.route("**/api/platform/client/personal-info", (route) => {
    state = { current_step: "id_verification", case_status: "ready_for_id_verification", required_action: "UPLOAD_NEW_ID_IMAGE" };
    return route.fulfill({ json: { accepted: true } });
  });
  let selfieUploaded = false;
  let pollsAfterSelfie = 0;
  await page.route("**/api/platform/client/session", (route) => {
    if (selfieUploaded) {
      pollsAfterSelfie++;
      if (pollsAfterSelfie >= 2) {
        state = {
          session_status: "linked_to_case",
          case_status: "verified",
          current_step: "completed",
          required_action: "NONE",
          verification_outcome: "VERIFIED",
        };
      }
    }
    return route.fulfill({ json: { ...base, ...state } });
  });
  await page.route("**/api/platform/client/id-document", (route) => {
    state = {
      session_status: "linked_to_case",
      case_status: "id_verification_passed",
      current_step: "biometric_start",
      required_action: "WAIT",
    };
    return route.fulfill({ json: { document_id: "synthetic-doc", next_step: "biometric_start" } });
  });
  await page.route("**/api/platform/client/biometric/start", (route) => {
    startCalls++;
    state = {
      session_status: "linked_to_case",
      case_status: "biometric_awaiting_selfie",
      current_step: "selfie_capture",
      required_action: "NONE",
    };
    return route.fulfill({
      json: {
        capture_instructions: ["CAPTURE_ONE_CLEAR_FACE_SELFIE"],
        attempts_remaining: { selfie_quality: 3 },
      },
    });
  });
  await page.route("**/api/platform/client/selfie", (route) => {
    selfieUploaded = true;
    state = {
      session_status: "linked_to_case",
      case_status: "biometric_verification_in_progress",
      current_step: "biometric_verification_in_progress",
      required_action: "WAIT",
    };
    return route.fulfill({ json: { accepted: true } });
  });
  return () => startCalls;
}

async function uploadPhoto(page: Page) {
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
  await page.locator('input[type="file"]').setInputFiles({
    name: "synthetic.jpg",
    mimeType: "image/jpeg",
    buffer: Buffer.from(base64, "base64"),
  });
  await expect(
    page.getByRole("button", { name: "Upload photo" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Upload photo" }).click();
}

test("ID passed -> biometric start -> selfie -> processing -> verified", async ({
  page,
}) => {
  const getStartCalls = await mockApi(page, {
    session_status: "consent_pending",
    case_status: null,
    current_step: "consent",
    required_action: "NONE",
  });
  await page.addInitScript(() => sessionStorage.setItem("locale", "en"));
  await page.goto("/client/redeem?token=synthetic-launch-token");
  await expect(page).not.toHaveURL(/token=/);
  await expect(
    page.getByRole("heading", { name: "Your information is handled with care" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "I agree and continue" }).click();

  await page.getByLabel("Full name").fill("Synthetic Example");
  await page.getByLabel("Date of birth").fill("2000-01-01");
  await page.getByLabel("Address").fill("1 Example Street, Cairo");
  await page.getByLabel("National ID number").fill("30001010100111");
  await page.getByRole("button", { name: "Continue" }).click();

  await uploadPhoto(page);
  await expect(
    page.getByRole("heading", { name: "Take a selfie" }),
  ).toBeVisible();
  await expect(page.getByText("Take one clear selfie")).toBeVisible();
  await page.getByRole("button", { name: "Continue to camera" }).click();
  await expect.poll(getStartCalls).toBe(1);
  await uploadPhoto(page);
  await expect(
    page.getByRole("heading", { name: "We are working on your request" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Your request is complete" }),
  ).toBeVisible();
  expect(await page.locator("body").innerText()).not.toMatch(forbidden);
});
