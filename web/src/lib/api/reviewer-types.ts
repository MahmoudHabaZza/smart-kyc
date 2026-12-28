export type ReviewerProfile = {
  id: string;
  email: string;
  full_name: string;
  role: string;
  bank_id: string | null;
  is_active: boolean;
};

export type ReviewReason = { code: string; text: string };
export type ReviewQueueItem = {
  case_id: string;
  client_reference: string;
  national_id: string;
  origin: string;
  reason_codes: ReviewReason[];
  age_seconds: number;
  created_at: string;
};
export type ReviewQueueResponse = {
  items: ReviewQueueItem[];
  offset: number;
  limit: number;
};

export type ReviewComparison = {
  submitted: string;
  ocr: string;
  match: boolean;
  similarity: number;
  mismatch: boolean;
};
export type ReviewTimelineStage = {
  stage: string;
  status: string;
  score: number | null;
  indicators: Record<string, unknown>;
  attempt_number: number;
  provider: string | null;
  started_at: string | null;
  completed_at: string | null;
};
export type ReviewDocument = {
  id: string;
  kind: "id_front" | "extracted_portrait" | "selfie" | string;
  version: number;
  created_at: string;
};
export type ReviewCaseDetail = {
  case_id: string;
  client_reference: string | null;
  status: string;
  comparison: Record<string, ReviewComparison>;
  timeline: ReviewTimelineStage[];
  score_evaluation: {
    outcome: string;
    overall_score: number;
    component_scores: Record<string, number>;
    normalized_weights: Record<string, number>;
    thresholds: Record<string, number>;
    reason_codes: string[];
  } | null;
  internal_gates: {
    blacklist_status: string | null;
    government_status: string | null;
    reason_codes: string[];
    decision_reason_codes: string[];
  };
  risk_indicators: string[];
  documents: ReviewDocument[];
  task: {
    id: string;
    status: string;
    origin: string;
    reason_codes: string[];
    resolution: string | null;
  };
  allowed_actions: string[];
};
export type ReviewNotificationsResponse = {
  items: Array<{
    id: string;
    type: string;
    task_id: string;
    case_id: string;
    origin: string;
    reason_codes: string[];
    created_at: string;
    read: boolean;
  }>;
};
export type ReviewerHistoryResponse = {
  items: Array<{
    case_id: string;
    action: string;
    timestamp: string;
    outcome: string;
    reason_code: string;
    justification: string;
  }>;
  offset: number;
  limit: number;
};
