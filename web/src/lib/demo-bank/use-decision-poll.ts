"use client";

import { useCallback, useEffect, useState } from "react";
import type { DemoBankDecisionPayload } from "./types";

export type DecisionViewState =
  | "loading"
  | "pending"
  | "unknown"
  | "unavailable"
  | "verified"
  | "rejected"
  | "cancelled";

// 2 s, then 4 s, then 8 s maximum between polls while no final decision exists.
export const POLL_DELAYS_MS = [2000, 4000, 8000] as const;

export function useDecisionPoll(sessionId: string | null): {
  view: DecisionViewState;
  signatureVerified: boolean;
  retry: () => void;
} {
  const [view, setView] = useState<DecisionViewState>("loading");
  const [signatureVerified, setSignatureVerified] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);

  const retry = useCallback(() => {
    setRetryNonce((value) => value + 1);
  }, []);

  useEffect(() => {
    setView("loading");
    setSignatureVerified(false);
    const targetSessionId: string = sessionId ?? "";
    if (!targetSessionId) return;

    let cancelled = false;
    let done = false;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;

    function scheduleNext() {
      if (cancelled || done || timer !== null) return;
      const delay = POLL_DELAYS_MS[Math.min(attempt, POLL_DELAYS_MS.length - 1)];
      attempt += 1;
      timer = setTimeout(() => {
        timer = null;
        void run();
      }, delay);
    }

    async function run() {
      if (cancelled || done || inFlight) return;
      if (document.visibilityState === "hidden") return;
      inFlight = true;
      try {
        const response = await fetch(
          `/api/demo-bank/decisions/${encodeURIComponent(targetSessionId)}`,
          { method: "GET", cache: "no-store" },
        );
        if (cancelled || done) return;
        if (response.status === 404) {
          setView("pending");
          scheduleNext();
          return;
        }
        if (!response.ok) {
          setView("unavailable");
          scheduleNext();
          return;
        }
        const data = (await response.json()) as Partial<DemoBankDecisionPayload> & {
          signatureVerified?: boolean;
        };
        if (cancelled || done) return;
        if (
          data?.state === "final" &&
          (data.outcome === "verified" ||
            data.outcome === "rejected" ||
            data.outcome === "cancelled")
        ) {
          setView(data.outcome);
          setSignatureVerified(data.signatureVerified === true);
          done = true;
          return;
        }
        if (data?.state === "pending") {
          setView("pending");
          scheduleNext();
        } else {
          setView("unknown");
          scheduleNext();
        }
      } catch {
        if (cancelled || done) return;
        setView("unavailable");
        scheduleNext();
      } finally {
        inFlight = false;
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === "hidden") {
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
        }
      } else if (!cancelled && !done && !inFlight && timer === null) {
        void run();
      }
    }

    document.addEventListener("visibilitychange", onVisibilityChange);
    void run();

    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [sessionId, retryNonce]);

  return { view, signatureVerified, retry };
}
