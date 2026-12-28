"use client";

import { AlertTriangle, Check, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { ReviewerActionDialog } from "@/components/reviewer/action-dialog";
import { ReviewerDocumentImage } from "@/components/reviewer/document-image";
import { useReviewerAuth } from "@/components/reviewer/auth";
import { useLocale } from "@/components/locale-provider";
import { api } from "@/lib/api/client";
import type { ReviewCaseDetail } from "@/lib/api/reviewer-types";
import { mapAllowedActions, type ReviewActionName } from "@/lib/reviewer/actions";

const fields = ["full_name", "date_of_birth", "gender", "address", "national_id"];
function number(value: number | null | undefined, locale: string) {
  return value === null || value === undefined ? "—" : new Intl.NumberFormat(locale, { maximumFractionDigits: 4 }).format(value);
}
function statusLabel(value: string | null | undefined) {
  return value ? value.replaceAll("_", " ") : "—";
}

export default function ReviewerCasePage() {
  const { caseId } = useParams<{ caseId: string }>();
  const router = useRouter();
  const { locale, rt } = useLocale();
  const { token, profile } = useReviewerAuth();
  const [detail, setDetail] = useState<ReviewCaseDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [action, setAction] = useState<ReviewActionName | null>(null);
  const allowedActions = useMemo(() => mapAllowedActions(detail?.allowed_actions), [detail?.allowed_actions]);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setDetail(await api.reviewer.caseDetail(token, caseId));
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [caseId, token]);
  useEffect(() => { void load(); }, [load]);

  if (loading) return <div className="reviewer-skeleton" role="status">{rt("loading")}</div>;
  if (failed || !detail) return <section className="reviewer-page"><div className="reviewer-alert" role="alert">{rt("notFound")}</div><button className="reviewer-button" type="button" onClick={() => void load()}>{rt("refreshCase")}</button></section>;

  const fieldLabels: Record<string, string> = {
    full_name: rt("valueFullName"),
    date_of_birth: rt("valueDateOfBirth"),
    gender: rt("valueGender"),
    address: rt("valueAddress"),
    national_id: rt("valueNationalId"),
  };
  return (
    <section className="reviewer-page reviewer-case-page" aria-labelledby="reviewer-case-title">
      <div className="reviewer-page-heading">
        <div><Link className="reviewer-back-link" href={`/${locale}/reviewer`}>← {rt("backQueue")}</Link><p className="reviewer-eyebrow">{detail.client_reference ?? "—"}</p><h1 id="reviewer-case-title">{rt("caseTitle")}</h1><p className="reviewer-mono">{detail.case_id}</p></div>
        <button className="reviewer-button" type="button" onClick={() => void load()}><RefreshCw size={18} aria-hidden="true" /> {rt("refreshCase")}</button>
      </div>
      <section className="reviewer-section" aria-labelledby="reviewer-comparison-title">
        <h2 id="reviewer-comparison-title">{rt("submitted")} · {rt("idRead")}</h2>
        <div className="reviewer-comparison-scroll"><table className="reviewer-table reviewer-comparison"><thead><tr><th scope="col">{rt("valueFullName")}</th><th scope="col">{rt("submitted")}</th><th scope="col">{rt("idRead")}</th><th scope="col">{rt("similarity")}</th><th scope="col">{rt("stageStatus")}</th></tr></thead><tbody>
          {fields.map((field) => {
            const pair = detail.comparison[field];
            if (!pair) return null;
            return <tr className={pair.mismatch ? "reviewer-mismatch" : "reviewer-match"} key={field}>
              <th scope="row">{fieldLabels[field]}</th><td>{pair.submitted || rt("notAvailable")}</td><td>{pair.ocr || rt("notAvailable")}</td><td>{new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(pair.similarity)}</td>
              <td><span className="reviewer-match-label">{pair.mismatch ? <><AlertTriangle size={17} aria-hidden="true" /> {rt("mismatch")}</> : <><Check size={17} aria-hidden="true" /> {rt("match")}</>}</span></td>
            </tr>;
          })}
        </tbody></table></div>
      </section>

      <section className="reviewer-section" aria-labelledby="reviewer-documents-title">
        <h2 id="reviewer-documents-title">{rt("documents")}</h2>
        {detail.documents.length ? <div className="reviewer-document-grid">{detail.documents.map((document) => <ReviewerDocumentImage key={document.id} token={token} caseId={detail.case_id} document={document} reviewerEmail={profile.email} />)}</div> : <p>{rt("notAvailable")}</p>}
      </section>

      <section className="reviewer-section" aria-labelledby="reviewer-timeline-title">
        <h2 id="reviewer-timeline-title">{rt("timeline")}</h2>
        {detail.timeline.length ? <ol className="reviewer-timeline">{detail.timeline.map((stage, index) => <li key={`${stage.stage}-${stage.attempt_number}-${index}`}>
          <header><h3>{statusLabel(stage.stage)}</h3><span className={`reviewer-status is-${stage.status.toLowerCase()}`}>{statusLabel(stage.status)}</span></header>
          <dl className="reviewer-definition-grid"><div><dt>{rt("stageScore")}</dt><dd>{number(stage.score, locale)}</dd></div><div><dt>{rt("attempt")}</dt><dd>{number(stage.attempt_number, locale)}</dd></div><div><dt>{rt("provider")}</dt><dd>{stage.provider ?? rt("notAvailable")}</dd></div><div><dt>{rt("started")}</dt><dd>{stage.started_at ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(stage.started_at)) : "—"}</dd></div><div><dt>{rt("completed")}</dt><dd>{stage.completed_at ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(stage.completed_at)) : "—"}</dd></div></dl>
          <div className="reviewer-code-list"><strong>{rt("indicators")}</strong>{Object.entries(stage.indicators ?? {}).map(([key, value]) => <span key={key}><code>{key}</code>: {typeof value === "string" ? value : JSON.stringify(value)}</span>)}</div>
        </li>)}</ol> : <p>{rt("notAvailable")}</p>}
      </section>

      {detail.score_evaluation && <section className="reviewer-section" aria-labelledby="reviewer-score-title">
        <h2 id="reviewer-score-title">{rt("scoreBreakdown")}</h2>
        <p>{rt("overallScore")}: <strong>{number(detail.score_evaluation.overall_score, locale)}</strong> · {statusLabel(detail.score_evaluation.outcome)}</p>
        <div className="reviewer-table-wrap"><table className="reviewer-table"><thead><tr><th scope="col">{rt("componentScores")}</th><th scope="col">{rt("weights")}</th><th scope="col">{rt("contributions")}</th><th scope="col">{rt("thresholds")}</th></tr></thead><tbody>{Object.entries(detail.score_evaluation.component_scores).map(([key, score]) => {
          const weight = detail.score_evaluation?.normalized_weights[key] ?? 0;
          const contribution = score * weight;
          const percent = Math.max(0, Math.min(100, score <= 1 ? score * 100 : score));
          return <tr key={key}><th scope="row">{key}</th><td>{number(weight, locale)}</td><td><span>{number(contribution, locale)}</span><div className="reviewer-score-bar" role="progressbar" aria-label={`${key} ${rt("contributions")}`} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><span style={{ width: `${percent}%` }} /></div></td><td>{number(detail.score_evaluation?.thresholds[key], locale)}</td></tr>;
        })}</tbody></table></div>
      </section>}

      <section className="reviewer-section reviewer-internal-grid" aria-labelledby="reviewer-internal-title">
        <div><h2 id="reviewer-internal-title">{rt("internalGates")}</h2><dl className="reviewer-definition-grid"><div><dt>blacklist_status</dt><dd>{statusLabel(detail.internal_gates.blacklist_status)}</dd></div><div><dt>government_status</dt><dd>{statusLabel(detail.internal_gates.government_status)}</dd></div></dl>
          <div className="reviewer-code-list"><strong>{rt("reasonCodes")}</strong>{[...detail.internal_gates.reason_codes, ...detail.internal_gates.decision_reason_codes].map((code, index) => <code key={`${code}-${index}`}>{code}</code>)}</div>
        </div>
        <div><h2>{rt("riskIndicators")}</h2>{detail.risk_indicators.length ? <ul className="reviewer-code-list">{detail.risk_indicators.map((code, index) => <li key={`${code}-${index}`}><code>{code}</code></li>)}</ul> : <p>{rt("notAvailable")}</p>}</div>
      </section>

      <section className="reviewer-section reviewer-task-panel" aria-labelledby="reviewer-task-title">
        <div><h2 id="reviewer-task-title">{rt("task")}</h2><dl className="reviewer-definition-grid"><div><dt>{rt("taskStatus")}</dt><dd>{statusLabel(detail.task.status)}</dd></div><div><dt>{rt("origin")}</dt><dd>{rt(`origin_${detail.task.origin}` as never)}</dd></div><div><dt>{rt("resolution")}</dt><dd>{statusLabel(detail.task.resolution)}</dd></div></dl></div>
        <div className="reviewer-action-buttons" aria-label={rt("allowedActions")}>
          {allowedActions.map((item) => <button key={item} className={`reviewer-button ${item === "reject" ? "danger" : "primary"}`} type="button" onClick={() => setAction(item)}>{rt(item === "request_resubmission" ? "requestResubmission" : item as "approve" | "reject")}</button>)}
          {!allowedActions.length && <span>{rt("notAvailable")}</span>}
        </div>
      </section>
      {action && <ReviewerActionDialog caseId={detail.case_id} action={action} onClose={() => setAction(null)} onRefresh={() => void load()} onSuccess={(status) => { setAction(null); router.push(`/${locale}/reviewer?updated=1&status=${encodeURIComponent(status)}`); }} />}
    </section>
  );
}
