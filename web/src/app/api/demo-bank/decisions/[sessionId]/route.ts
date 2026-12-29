import { NextResponse } from "next/server";
import { isDemoBankEnabled } from "@/lib/demo-bank/config";
import {
  isValidSessionId,
  type DemoBankFinalOutcome,
} from "@/lib/demo-bank/types";

function toFinalOutcome(value: unknown): DemoBankFinalOutcome | null {
  return value === "verified" || value === "rejected" || value === "cancelled"
    ? value
    : null;
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ sessionId: string }> },
) {
  if (!isDemoBankEnabled()) {
    return NextResponse.json({ error: "not_found" }, { status: 404 });
  }
  const { sessionId } = await context.params;
  if (!isValidSessionId(sessionId)) {
    return NextResponse.json({ error: "invalid_session" }, { status: 400 });
  }
  const base = process.env.MOCK_BANK_URL?.trim().replace(/\/+$/, "");
  if (!base) {
    return NextResponse.json({ state: "unavailable" }, { status: 503 });
  }

  try {
    const upstream = await fetch(
      `${base}/decisions/${encodeURIComponent(sessionId)}`,
      { method: "GET", cache: "no-store" },
    );
    if (upstream.status === 404) {
      // The mock bank stores accepted signed webhooks only; 404 means no signed
      // final decision has been delivered yet (processing or manual review).
      return NextResponse.json({ state: "pending" }, { status: 404 });
    }
    if (!upstream.ok) {
      return NextResponse.json({ state: "unavailable" }, { status: 502 });
    }
    const data = (await upstream.json()) as {
      session_id?: unknown;
      outcome?: unknown;
      signature_verified?: unknown;
      payload?: { outcome?: unknown } | null;
    };
    if (
      typeof data?.session_id === "string" &&
      data.session_id !== sessionId
    ) {
      return NextResponse.json({
        state: "unknown",
        outcome: "unknown",
        signatureVerified: false,
      });
    }
    const outcome = toFinalOutcome(
      typeof data?.payload?.outcome === "string"
        ? data.payload.outcome
        : data?.outcome,
    );
    const signatureVerified = data?.signature_verified === true;
    if (!outcome) {
      return NextResponse.json({
        state: "unknown",
        outcome: "unknown",
        signatureVerified,
      });
    }
    // Return only the safe outcome and signature flag. Never forward
    // reason_codes, payload, summary, signature, kid or canonical_json.
    return NextResponse.json({
      state: "final",
      outcome,
      signatureVerified,
    });
  } catch {
    return NextResponse.json({ state: "unavailable" }, { status: 503 });
  }
}
