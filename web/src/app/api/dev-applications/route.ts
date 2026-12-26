import { NextResponse } from "next/server";
export async function POST(request: Request) {
  if (
    process.env.NODE_ENV === "production" ||
    process.env.NEXT_PUBLIC_DEV_TOOLS !== "true"
  )
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  const base = process.env.MOCK_BANK_URL;
  if (!base)
    return NextResponse.json(
      { error: "Mock service unavailable" },
      { status: 503 },
    );
  let input: { client_reference?: string };
  try {
    input = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid request" }, { status: 400 });
  }
  const reference =
    input.client_reference?.slice(0, 100) || `web-demo-${crypto.randomUUID()}`;
  try {
    const response = await fetch(`${base.replace(/\/$/, "")}/applications`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        client_reference: reference,
        failures_remaining: 0,
      }),
      cache: "no-store",
    });
    if (!response.ok)
      return NextResponse.json(
        { error: "Mock service unavailable" },
        { status: 502 },
      );
    const application = await response.json();
    return NextResponse.json(application);
  } catch {
    return NextResponse.json(
      { error: "Mock service unavailable" },
      { status: 503 },
    );
  }
}
