"use client";

import { useEffect } from "react";
import { REVIEWER_IDLE_MS } from "./session";

const activityEvents = ["pointerdown", "keydown", "scroll", "touchstart"] as const;

export function useInactivityLogout(
  active: boolean,
  onExpire: () => void,
  timeoutMs = REVIEWER_IDLE_MS,
) {
  useEffect(() => {
    if (!active) return;
    let timer: ReturnType<typeof setTimeout>;
    const reset = () => {
      clearTimeout(timer);
      timer = setTimeout(onExpire, timeoutMs);
    };
    activityEvents.forEach((event) => document.addEventListener(event, reset, { passive: true }));
    reset();
    return () => {
      clearTimeout(timer);
      activityEvents.forEach((event) => document.removeEventListener(event, reset));
    };
  }, [active, onExpire, timeoutMs]);
}
