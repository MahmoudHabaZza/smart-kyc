import { NextResponse } from "next/server";
import { isDemoBankEnabled } from "@/lib/demo-bank/config";
import { isHttpUrl, isValidSessionId } from "@/lib/demo-bank/types";

export async function POST() {
  if (!isDemoBankEnabled()) {
    return NextResponse.json({ error: "not_found" }, { status: 404 });
  }
  const base = process.env.MOCK_BANK_URL?.trim().replace(/\/+$/, "");
  if (!base) {
    return NextResponse.json({ error: "unavailable" }, { status: 503 });
  }
  // The bank credential stays on the mock bank server. The return URL override,
  // when used, comes only from server environment (never from browser input).
  const body: Record<string, unknown> = {
    client_reference: `demo-bank-${crypto.randomUUID()}`,
    failures_remaining: 0,
  };
  const returnUrl = process.env.DEMO_BANK_RETURN_URL?.trim();
  if (returnUrl) body.return_url = returnUrl;

  try {
    const upstream = await fetch(`${base}/applications`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    if (!upstream.ok) {
      return NextResponse.json({ error: "unavailable" }, { status: 502 });
    }
    const data = (await upstream.json()) as {
      verification_url?: unknown;
      session_id?: unknown;
    };
    if (
      !isHttpUrl(data?.verification_url) ||
      !isValidSessionId(data?.session_id)
    ) {
      return NextResponse.json({ error: "unavailable" }, { status: 502 });
    }
    // Never log or persist verification_url: it carries a one-time launch token.
    return NextResponse.json({
      verification_url: data.verification_url,
      session_id: data.session_id,
    });
  } catch {
    return NextResponse.json({ error: "unavailable" }, { status: 503 });
  }
}
