"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useDemoBankCopy } from "@/lib/demo-bank/copy";
import { redirectBrowser } from "@/lib/demo-bank/navigate";
import { readDemoBankSession, saveDemoBankSession } from "@/lib/demo-bank/storage";
import { isHttpUrl, isValidSessionId } from "@/lib/demo-bank/types";
import { DemoBankShell } from "./shell";

export function DemoBankHome() {
  const dt = useDemoBankCopy();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [savedSessionId, setSavedSessionId] = useState<string | null>(null);

  useEffect(() => {
    setSavedSessionId(readDemoBankSession().sessionId);
  }, []);

  async function openAccount() {
    if (busy) return;
    setBusy(true);
    setError(false);
    try {
      const response = await fetch("/api/demo-bank/applications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      if (!response.ok) {
        setError(true);
        setBusy(false);
        return;
      }
      const data = (await response.json()) as {
        verification_url?: unknown;
        session_id?: unknown;
      };
      if (
        !isHttpUrl(data?.verification_url) ||
        !isValidSessionId(data?.session_id)
      ) {
        setError(true);
        setBusy(false);
        return;
      }
      saveDemoBankSession(data.session_id);
      redirectBrowser(data.verification_url);
      // Keep busy=true while the browser navigates to the verification link.
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  return (
    <DemoBankShell>
      <section className="card db-card">
        <h1>{dt("homeTitle")}</h1>
        <p>{dt("homeBody")}</p>
        <button
          type="button"
          className="btn db-primary"
          disabled={busy}
          onClick={() => void openAccount()}
        >
          {busy ? dt("starting") : dt("openAccount")}
        </button>
        {error && (
          <p role="alert" className="error">
            {dt("startError")}
          </p>
        )}
        {savedSessionId && (
          <div className="db-resume">
            <h2>{dt("resumeTitle")}</h2>
            <p>{dt("resumeBody")}</p>
            <Link href="/return" className="btn secondary db-link">
              {dt("resumeCta")}
            </Link>
          </div>
        )}
      </section>
    </DemoBankShell>
  );
}
