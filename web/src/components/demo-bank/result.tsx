"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useDemoBankCopy } from "@/lib/demo-bank/copy";
import { saveDemoBankSession } from "@/lib/demo-bank/storage";
import { useDecisionPoll } from "@/lib/demo-bank/use-decision-poll";
import { DemoBankShell } from "./shell";

export function DemoBankResult({
  sessionId,
  outcomeHint = null,
}: {
  sessionId: string | null;
  outcomeHint?: string | null;
}) {
  const dt = useDemoBankCopy();
  const { view, signatureVerified, retry } = useDecisionPoll(sessionId);

  useEffect(() => {
    if (sessionId) saveDemoBankSession(sessionId);
  }, [sessionId]);

  const homeLink = (
    <Link href="/demo-bank" className="btn secondary db-link">
      {dt("backHome")}
    </Link>
  );

  const leaveLink = (
    <Link href="/demo-bank" className="btn secondary db-link">
      {dt("comeBackLater")}
    </Link>
  );

  return (
    <DemoBankShell>
      <section className="card db-card" aria-live="polite">
        {!sessionId || view === "loading" ? (
          <>
            <h1>{sessionId ? dt("loading") : dt("noSessionTitle")}</h1>
            {!sessionId && (
              <>
                <p>{dt("noSessionBody")}</p>
                {homeLink}
              </>
            )}
          </>
        ) : view === "verified" ? (
          <>
            <h1>{dt("verifiedTitle")}</h1>
            <p>{dt("verifiedBody")}</p>
            {signatureVerified && (
              <p className="db-badge" data-testid="signature-badge">
                {dt("signatureBadge")}
              </p>
            )}
            <div className="db-actions">{homeLink}</div>
          </>
        ) : view === "rejected" ? (
          <>
            <h1>{dt("rejectedTitle")}</h1>
            <p>{dt("rejectedBody")}</p>
            <div className="db-actions">{homeLink}</div>
          </>
        ) : view === "cancelled" ? (
          <>
            <h1>{dt("cancelledTitle")}</h1>
            <p>{dt("cancelledBody")}</p>
            <div className="db-actions">{homeLink}</div>
          </>
        ) : view === "pending" ? (
          <>
            <h1>
              {outcomeHint === "pending_review"
                ? dt("pendingReviewTitle")
                : dt("pendingTitle")}
            </h1>
            <p>
              {outcomeHint === "pending_review"
                ? dt("pendingReviewBody")
                : dt("pendingBody")}
            </p>
            <p className="db-muted">{dt("savedHint")}</p>
            <div className="db-actions">
              <button
                type="button"
                className="btn secondary"
                onClick={() => retry()}
              >
                {dt("retryNow")}
              </button>
              {leaveLink}
            </div>
          </>
        ) : view === "unknown" ? (
          <>
            <h1>{dt("unknownTitle")}</h1>
            <p>{dt("unknownBody")}</p>
            <p className="db-muted">{dt("savedHint")}</p>
            <div className="db-actions">
              <button
                type="button"
                className="btn secondary"
                onClick={() => retry()}
              >
                {dt("retryNow")}
              </button>
              {leaveLink}
            </div>
          </>
        ) : (
          <>
            <h1>{dt("unavailableTitle")}</h1>
            <p>{dt("unavailableBody")}</p>
            <div className="db-actions">
              <button
                type="button"
                className="btn secondary"
                onClick={() => retry()}
              >
                {dt("retryNow")}
              </button>
              {leaveLink}
            </div>
          </>
        )}
      </section>
    </DemoBankShell>
  );
}
