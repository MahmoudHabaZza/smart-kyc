"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useDemoBankCopy } from "@/lib/demo-bank/copy";
import {
  readDemoBankSession,
  saveDemoBankSession,
  toOutcomeHint,
} from "@/lib/demo-bank/storage";
import { isValidSessionId, type DemoBankOutcomeHint } from "@/lib/demo-bank/types";
import { DemoBankResult } from "./result";
import { DemoBankShell } from "./shell";

type ReturnState = {
  sessionId: string | null;
  outcomeHint: DemoBankOutcomeHint | null;
};

export function DemoBankReturnClient() {
  const search = useSearchParams();
  const dt = useDemoBankCopy();
  const [state, setState] = useState<ReturnState | null>(null);

  useEffect(() => {
    // Query parameters are untrusted hints only. They never produce an outcome.
    const rawId = search.get("session_id");
    const rawHint = toOutcomeHint(search.get("outcome"));
    const stored = readDemoBankSession();
    const sessionId = isValidSessionId(rawId) ? rawId : stored.sessionId;
    const outcomeHint = rawHint ?? stored.outcomeHint;
    if (sessionId) saveDemoBankSession(sessionId, outcomeHint);
    if (window.location.search) {
      window.history.replaceState(null, "", "/return");
    }
    setState({ sessionId, outcomeHint });
  }, [search]);

  if (!state) {
    return (
      <DemoBankShell>
        <section className="card db-card" aria-busy="true">
          <h1>{dt("loading")}</h1>
        </section>
      </DemoBankShell>
    );
  }

  return (
    <DemoBankResult
      sessionId={state.sessionId}
      outcomeHint={state.outcomeHint}
    />
  );
}
