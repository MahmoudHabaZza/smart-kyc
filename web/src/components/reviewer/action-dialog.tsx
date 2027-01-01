"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale } from "@/components/locale-provider";
import { api, ApiError } from "@/lib/api/client";
import { reviewerErrorMessage } from "@/lib/reviewer/errors";
import { validateJustification, type ReviewActionName } from "@/lib/reviewer/actions";
import { useReviewerAuth } from "./auth";

export function ReviewerActionDialog({
  caseId,
  action,
  onClose,
  onSuccess,
  onRefresh,
}: {
  caseId: string;
  action: ReviewActionName;
  onClose: () => void;
  onSuccess: (status: string) => void;
  onRefresh: () => void;
}) {
  const { token } = useReviewerAuth();
  const { rt } = useLocale();
  const dialog = useRef<HTMLDivElement>(null);
  const [justification, setJustification] = useState("");
  const [group, setGroup] = useState<"id" | "biometric">("id");
  const inFlightRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const [retryable, setRetryable] = useState(false);

  useEffect(() => {
    dialog.current?.querySelector<HTMLElement>("textarea,select,button")?.focus();
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
      if (event.key !== "Tab" || !dialog.current) return;
      const focusable = Array.from(dialog.current.querySelectorAll<HTMLElement>("button:not(:disabled), textarea, select"));
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const validation = validateJustification(justification);
  const boundsKey =
    validation === "long"
      ? "justificationMax"
      : validation === "short" && justification.length > 0
        ? "justificationMin"
        : null;
  async function submit(event?: React.FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    if (inFlightRef.current || busy) return;
    if (validation) {
      setErrorKey(validation === "short" ? "justificationMin" : "justificationMax");
      return;
    }
    inFlightRef.current = true;
    setBusy(true);
    setErrorKey(null);
    setRetryable(false);
    try {
      const result = action === "request_resubmission"
        ? await api.reviewer.requestResubmission(token, caseId, group, justification.trim())
        : await api.reviewer.action(token, caseId, action, justification.trim());
      onSuccess(typeof result.status === "string" ? result.status : "pending_manual_review");
    } catch (caught) {
      const mapped = reviewerErrorMessage(caught);
      setErrorKey(mapped);
      setRetryable(mapped === "rescreenFailed" || mapped === "networkError");
      if (caught instanceof ApiError && (caught.code === "REVIEW_TASK_ALREADY_RESOLVED" || caught.code === "REVIEW_CASE_NOT_ACTIONABLE"))
        setRetryable(false);
    } finally {
      inFlightRef.current = false;
      setBusy(false);
    }
  }

  const titleKey = action === "approve" ? "approve" : action === "reject" ? "reject" : "requestResubmission";
  return (
    <div className="reviewer-dialog-backdrop">
      <div className="reviewer-dialog" role="dialog" aria-modal="true" aria-labelledby="review-action-title" ref={dialog}>
        <h2 id="review-action-title">{rt("confirmAction")}: {rt(titleKey)}</h2>
        {action === "approve" && <p className="reviewer-info-note">{rt("approveNote")}</p>}
        {action === "request_resubmission" && <label className="reviewer-field"><span>{rt("chooseGroup")}</span><select value={group} onChange={(event) => setGroup(event.target.value as "id" | "biometric")}><option value="id">{rt("groupId")}</option><option value="biometric">{rt("groupBiometric")}</option></select></label>}
        <form className="reviewer-form" onSubmit={(event) => void submit(event)}>
          <label className="reviewer-field"><span>{rt("justification")}</span><textarea value={justification} maxLength={1001} onChange={(event) => setJustification(event.target.value)} aria-describedby="reviewer-justification-hint reviewer-justification-count" aria-invalid={Boolean(boundsKey || errorKey === "justificationMin" || errorKey === "justificationMax")} /></label>
          <p id="reviewer-justification-hint" className="reviewer-hint">{rt("justificationHint")}</p>
          <p id="reviewer-justification-count" className="reviewer-counter" aria-live="polite">{rt("characters", { count: justification.length })}</p>
          {boundsKey && <p className="reviewer-hint reviewer-justification-bounds" data-testid="justification-bounds-hint">{rt(boundsKey)}</p>}
          {errorKey && <div className="reviewer-alert" role="alert">{rt(errorKey as never)}</div>}
          {retryable && <button type="button" className="reviewer-button primary" disabled={busy || Boolean(validation)} onClick={() => void submit()}>{errorKey === "networkError" ? rt("retry") : rt("retryApproval")}</button>}
          {(errorKey === "alreadyResolved" || errorKey === "notActionable" || errorKey === "screeningNotClear") && <button type="button" className="reviewer-button" onClick={() => { onRefresh(); onClose(); }}>{rt("refresh")}</button>}
          <div className="reviewer-dialog-actions">
            <button type="button" className="reviewer-button" disabled={busy} onClick={onClose}>{rt("cancel")}</button>
            <button type="submit" className={`reviewer-button ${action === "reject" ? "danger" : "primary"}`} disabled={busy || Boolean(validation)}>{busy ? rt("saving") : rt("confirm")}</button>
          </div>
        </form>
      </div>
    </div>
  );
}
