export type SessionSnapshot = {
  session_id: string;
  session_status: string;
  case_status: string | null;
  current_step: string;
  retry_counters_remaining: Record<string, number>;
  id_document_uploaded?: boolean;
  id_document_version?: number | null;
  last_error_codes?: string[];
  id_current_stage?: string | null;
  id_failure_codes?: string[];
  id_mismatched_fields?: string[];
  biometric_current_stage?: string | null;
  biometric_failure_codes?: string[];
  biometric_attempts_remaining?: Record<string, number>;
  automated_current_stage?: string | null;
  verification_outcome?: string;
  total_selfie_uploads?: number;
  required_action?: string;
  total_uploads_remaining?: number;
  expires_at: string;
  return_url: string | null;
  redirect?: { redirect_url: string } | null;
};
export type PersonalInfo = {
  full_name: string;
  date_of_birth: string;
  address: string;
  national_id: string;
  gender: "male" | "female";
};
export type ConsentNotice = {
  version: string;
  language: "ar" | "en";
  text: string;
  content_hash: string;
};
export type RedeemResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
  session_id: string;
};
