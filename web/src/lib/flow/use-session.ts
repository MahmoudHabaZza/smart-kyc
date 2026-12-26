"use client";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import type { SessionSnapshot } from "@/lib/api/types";
import { deriveScreen } from "./derive-screen";
export function useSession(token: string | null) {
  const [delay, setDelay] = useState(2000);
  const query = useQuery({
    queryKey: ["client-session", token],
    queryFn: () => api.session(token!),
    enabled: !!token,
    refetchInterval: (q) => {
      const data = q.state.data as SessionSnapshot | undefined;
      const terminal =
        data &&
        (["VERIFIED", "VERIFICATION_REJECTED", "PENDING_REVIEW"].includes(
          data.verification_outcome ?? "",
        ) ||
          ["expired", "rejected", "cancelled_consent_declined"].includes(
            data.session_status,
          ));
      const processing =
        data &&
        [
          "id_verification_in_progress",
          "biometric_verification_in_progress",
          "verification_in_progress",
        ].includes(data.current_step);
      return terminal ||
        !processing ||
        (typeof document !== "undefined" && document.hidden)
        ? false
        : delay;
    },
    refetchOnWindowFocus: false,
    retry: false,
  });
  const { refetch } = query;
  useEffect(() => {
    if (!token) return;
    const visible = () => {
      if (!document.hidden) void refetch();
    };
    document.addEventListener("visibilitychange", visible);
    return () => document.removeEventListener("visibilitychange", visible);
  }, [token, refetch]);
  useEffect(() => {
    if (query.isError) setDelay((value) => Math.min(5000, value + 1000));
    else if (query.isSuccess) setDelay(2000);
  }, [query.isError, query.isSuccess, query.dataUpdatedAt]);
  return {
    session: query.data ?? null,
    error: query.error,
    screen: deriveScreen(query.data),
  };
}
