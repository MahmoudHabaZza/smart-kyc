"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useReviewerAuth } from "@/components/reviewer/auth";
import { useLocale } from "@/components/locale-provider";
import { api } from "@/lib/api/client";
import type { ReviewerHistoryResponse } from "@/lib/api/reviewer-types";

const pageSize = 50;
export default function ReviewerHistoryPage() {
  const { token } = useReviewerAuth();
  const { locale, rt } = useLocale();
  const [items, setItems] = useState<ReviewerHistoryResponse["items"]>([]);
  const [offset, setOffset] = useState(0);
  const [createdFrom, setCreatedFrom] = useState("");
  const [createdTo, setCreatedTo] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("");
  const [reasonFilter, setReasonFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      const result = await api.reviewer.history(token, {
        created_from: createdFrom ? `${createdFrom}T00:00:00` : undefined,
        created_to: createdTo ? `${createdTo}T23:59:59` : undefined,
        offset,
        limit: pageSize,
      });
      setItems(result.items);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [createdFrom, createdTo, offset, token]);
  useEffect(() => { void load(); }, [load]);

  const visible = useMemo(() => items.filter((item) =>
    (!actionFilter || item.action === actionFilter) &&
    (!outcomeFilter || item.outcome === outcomeFilter) &&
    (!reasonFilter || item.reason_code === reasonFilter)), [actionFilter, items, outcomeFilter, reasonFilter]);
  const reasons = Array.from(new Set(items.map((item) => item.reason_code)));

  return (
    <section className="reviewer-page" aria-labelledby="reviewer-history-title">
      <div className="reviewer-page-heading"><div><p className="reviewer-eyebrow">{rt("history")}</p><h1 id="reviewer-history-title">{rt("historyTitle")}</h1><p>{rt("historyIntro")}</p></div><button className="reviewer-button" type="button" onClick={() => void load()}>{rt("refresh")}</button></div>
      <section className="reviewer-filter-panel"><div className="reviewer-filter-grid">
        <label className="reviewer-field"><span>{rt("fromDate")}</span><input type="date" value={createdFrom} onChange={(event) => { setCreatedFrom(event.target.value); setOffset(0); }} /></label>
        <label className="reviewer-field"><span>{rt("toDate")}</span><input type="date" value={createdTo} onChange={(event) => { setCreatedTo(event.target.value); setOffset(0); }} /></label>
        <label className="reviewer-field"><span>{rt("actionFilter")}</span><select value={actionFilter} onChange={(event) => setActionFilter(event.target.value)}><option value="">{rt("all")}</option><option value="approve">{rt("action_approve")}</option><option value="reject">{rt("action_reject")}</option><option value="request-resubmission">{rt("action_request-resubmission")}</option></select></label>
        <label className="reviewer-field"><span>{rt("outcomeFilter")}</span><select value={outcomeFilter} onChange={(event) => setOutcomeFilter(event.target.value)}><option value="">{rt("all")}</option><option value="APPROVED">{rt("approveOutcome")}</option><option value="REJECTED">{rt("rejectOutcome")}</option><option value="RESUBMISSION_REQUESTED">{rt("resubmissionOutcome")}</option></select></label>
        <label className="reviewer-field"><span>{rt("reasonCodeFilter")}</span><select value={reasonFilter} onChange={(event) => setReasonFilter(event.target.value)}><option value="">{rt("all")}</option>{reasons.map((reason) => <option key={reason}>{reason}</option>)}</select></label>
      </div></section>
      {loading ? <div className="reviewer-skeleton" role="status">{rt("loading")}</div> : failed ? <div className="reviewer-alert" role="alert">{rt("loadError")} <button className="reviewer-link-button" type="button" onClick={() => void load()}>{rt("tryAgain")}</button></div> : visible.length === 0 ? <div className="reviewer-empty" role="status">{rt("noHistory")}</div> : (
        <div className="reviewer-table-wrap"><table className="reviewer-table"><thead><tr><th scope="col">{rt("caseId")}</th><th scope="col">{rt("actionFilter")}</th><th scope="col">{rt("outcomeFilter")}</th><th scope="col">{rt("reasonCodes")}</th><th scope="col">{rt("createdAt")}</th><th scope="col">{rt("justification")}</th></tr></thead><tbody>{visible.map((item, index) => <tr key={`${item.case_id}-${item.timestamp}-${index}`}><td className="reviewer-mono">{item.case_id}</td><td>{rt(`action_${item.action}` as never)}</td><td>{item.outcome}</td><td><code>{item.reason_code}</code></td><td>{new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(item.timestamp))}</td><td><details><summary>{rt("justificationDetails")}</summary><p className="reviewer-justification-text">{item.justification}</p></details></td></tr>)}</tbody></table></div>
      )}
      <footer className="reviewer-pagination"><button className="reviewer-button" type="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - pageSize))}>{rt("previous")}</button><button className="reviewer-button" type="button" disabled={items.length < pageSize} onClick={() => setOffset(offset + pageSize)}>{rt("next")}</button></footer>
    </section>
  );
}
