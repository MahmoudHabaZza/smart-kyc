import fs from "node:fs";
const spec = JSON.parse(
  fs.readFileSync("../backend/docs/openapi.json", "utf8"),
);
const used: [string, string][] = [
  ["post", "/client/session/redeem"],
  ["get", "/client/consent-notice"],
  ["post", "/client/consent"],
  ["get", "/client/session"],
  ["post", "/client/personal-info"],
  ["post", "/client/personal-info/correction"],
  ["post", "/client/id-document"],
  ["post", "/client/biometric/start"],
  ["post", "/client/selfie"],
  ["post", "/auth/login"],
  ["get", "/auth/me"],
  ["get", "/review/cases"],
  ["get", "/review/cases/{case_id}"],
  ["get", "/review/cases/{case_id}/documents/{document_id}/content"],
  ["post", "/review/cases/{case_id}/approve"],
  ["post", "/review/cases/{case_id}/reject"],
  ["post", "/review/cases/{case_id}/request-resubmission"],
  ["get", "/review/notifications"],
  ["post", "/review/notifications/{notification_id}/read"],
  ["post", "/review/notifications/read-all"],
  ["get", "/review/my-decisions"],
];
const fields: Record<string, string[]> = {
  SessionStatusResponse: [
    "session_id",
    "session_status",
    "case_status",
    "current_step",
    "retry_counters_remaining",
    "id_document_uploaded",
    "id_document_version",
    "last_error_codes",
    "id_current_stage",
    "id_failure_codes",
    "id_mismatched_fields",
    "biometric_current_stage",
    "biometric_failure_codes",
    "biometric_attempts_remaining",
    "automated_current_stage",
    "verification_outcome",
    "total_selfie_uploads",
    "required_action",
    "total_uploads_remaining",
    "expires_at",
    "return_url",
    "redirect",
  ],
  ConsentNotice: ["version", "language", "text", "content_hash"],
  ConsentRequest: ["decision", "notice_version"],
  RedeemRequest: ["launch_token"],
  RedeemResponse: ["access_token", "token_type", "expires_in", "session_id"],
  PersonalInfoRequest: [
    "full_name",
    "date_of_birth",
    "address",
    "national_id",
    "gender",
  ],
  PersonalInfoCorrectionResponse: [
    "case_id",
    "case_status",
    "changed_fields",
    "national_id_masked",
    "next_step",
    "session_id",
  ],
  BiometricStartResponse: [
    "capture_instructions",
    "attempts_remaining",
    "case_id",
    "case_status",
  ],
  IdDocumentUploadResponse: [
    "document_id",
    "case_id",
    "case_status",
    "version",
    "checksum_sha256",
    "duplicate_document_hash",
    "next_step",
  ],
  SelfieUploadResponse: [
    "document_id",
    "case_id",
    "case_status",
    "version",
    "checksum_sha256",
    "duplicate_selfie_hash",
    "selfie_equals_id_image",
    "next_step",
  ],
  LoginRequest: ["email", "password"],
  LoginResponse: ["access_token", "token_type", "expires_in"],
  MeResponse: ["id", "email", "full_name", "role", "bank_id", "is_active"],
  ReviewActionRequest: ["justification"],
  ResubmissionRequest: ["justification", "group"],
};
const errors: string[] = [];
for (const [method, path] of used)
  if (!spec.paths?.[path]?.[method])
    errors.push(`${method.toUpperCase()} ${path} missing from OpenAPI`);
for (const [name, keys] of Object.entries(fields)) {
  const props = spec.components?.schemas?.[name]?.properties ?? {};
  for (const key of keys)
    if (!(key in props)) errors.push(`${name}.${key} missing from OpenAPI`);
}
if (errors.length) {
  console.error(errors.join("\n"));
  process.exitCode = 1;
} else
  console.log(
    `OpenAPI contract check passed: ${used.length} endpoint/method pairs and ${Object.values(fields).flat().length} fields.`,
  );
