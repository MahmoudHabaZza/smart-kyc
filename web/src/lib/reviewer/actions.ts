export type ReviewActionName = "approve" | "reject" | "request_resubmission";
const allowed = new Set<ReviewActionName>([
  "approve",
  "reject",
  "request_resubmission",
]);

export function mapAllowedActions(values: string[] | undefined): ReviewActionName[] {
  return (values ?? []).filter((value): value is ReviewActionName =>
    allowed.has(value as ReviewActionName),
  );
}

export function validateJustification(value: string): "short" | "long" | null {
  const length = value.trim().length;
  if (length < 10) return "short";
  if (length > 1000) return "long";
  return null;
}
