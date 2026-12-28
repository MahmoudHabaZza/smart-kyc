"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useLocale } from "@/components/locale-provider";
import { useReviewerAuth } from "@/components/reviewer/auth";
import { api } from "@/lib/api/client";
import type { ReviewQueueItem, ReviewQueueResponse } from "@/lib/api/reviewer-types";
import {
  parseQueueFilters,
  serializeQueueFilters,
  type QueueFilters,
} from "@/lib/reviewer/filters";
import { reviewerErrorMessage } from "@/lib/reviewer/errors";

const reasonCodes = [
  "AI_PROCESSING_FAILURE",
  "DATA_MISMATCH",
  "DATA_MISMATCH_PERSISTENT",
  "FORGERY_SUSPECTED",
  "LIVENESS_BORDERLINE",
  "FACE_MATCH_AMBIGUOUS",
  "BLACKLIST_UNAVAILABLE",
  "GOVERNMENT_UNAVAILABLE",
  "SCORE_BORDERLINE",
];
const origins = ["id", "biometric", "automated", "decision", "signing"];

type ReviewText = (key: never, values?: Record<string, string | number>) => string;
function reasonText(code: string, fromApi: string | undefined, rt: ReviewText) {
  if (fromApi) return fromApi;
  return reasonCodes.includes(code)
    ? rt(`reason_${code}` as never)
    : rt("reasonFallback" as never, { code });
}

function QueueRow({ item, status, mobile = false }: { item: ReviewQueueItem; status: QueueFilters["status"]; mobile?: boolean }) {
  const { locale, rt } = useLocale();
  const href = `/${locale}/reviewer/cases/${encodeURIComponent(item.case_id)}`;
  if (mobile)
    return (
      <li className="reviewer-mobile-card">
        <strong>{rt("caseId")}: </strong><Link href={href}>{item.case_id}</Link>
        <p>{rt("clientReference")}: {item.client_reference}</p>
        <p>{rt("maskedNationalId")}: {item.national_id}</p>
        <p>{rt("origin")}: {rt(`origin_${item.origin}` as never)}</p>
        <p>{rt("reasonCodes")}: {item.reason_codes.map((reason) => reasonText(reason.code, reason.text, rt)).join(" · ")}</p>
        <p>{rt("taskStatus")}: {rt(status === "OPEN" ? "open" : "resolved")}</p>
        <Link className="reviewer-button small" href={href}>{rt("openCase")}</Link>
      </li>
    );
  return (
    <tr>
      <td><Link className="reviewer-case-link" href={href}>{item.case_id}</Link></td>
      <td>{item.client_reference}</td>
      <td className="reviewer-mono">{item.national_id}</td>
      <td>{rt(`origin_${item.origin}` as never)}</td>
      <td><div className="reviewer-reason-list">{item.reason_codes.map((reason) => <span className="reviewer-reason" key={reason.code}><code>{reason.code}</code>{reasonText(reason.code, reason.text, rt)}</span>)}</div></td>
      <td>{new Intl.NumberFormat(locale).format(Math.floor(item.age_seconds / 60))} {locale === "ar" ? "دقيقة" : "min"}</td>
      <td><span className={`reviewer-status is-${status.toLowerCase()}`}>{rt(status === "OPEN" ? "open" : "resolved")}</span></td>
      <td>{new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(item.created_at))}</td>
      <td><Link className="reviewer-button small" href={href}>{rt("openCase")}</Link></td>
    </tr>
  );
}

export default function ReviewerQueuePage() {
  const { token } = useReviewerAuth();
  const { rt } = useLocale();
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const filters = useMemo(() => parseQueueFilters(searchParams.toString()), [searchParams]);
  const [data, setData] = useState<ReviewQueueResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [draftSearch, setDraftSearch] = useState(filters.search);
  const [notice] = useState(searchParams.get("updated") ? "actionSuccess" : null);
  useEffect(() => setDraftSearch(filters.search), [filters.search]);

  const load = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    setError(null);
    try {
      setData(await api.reviewer.cases(token, filters));
    } catch (caught) {
      const key = reviewerErrorMessage(caught);
      setError(key === "sessionExpired" ? "sessionExpired" : "loadError");
    } finally {
      setLoading(false);
    }
  }, [filters, token]);
  useEffect(() => {
    setLoading(true);
    void load();
    const interval = window.setInterval(() => void load(), 15_000);
    const onVisibility = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load]);

  const update = (patch: Partial<QueueFilters>) => {
    const next = { ...filters, ...patch };
    const query = serializeQueueFilters(next);
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  };
  const submitSearch = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    update({ search: draftSearch.trim(), offset: 0 });
  };
  const items = data?.items ?? [];

  return (
    <section className="reviewer-page" aria-labelledby="reviewer-queue-title">
      <div className="reviewer-page-heading">
        <div><p className="reviewer-eyebrow">{rt("queue")}</p><h1 id="reviewer-queue-title">{rt("queueTitle")}</h1><p>{rt("queueIntro")}</p></div>
        <button className="reviewer-button" type="button" onClick={() => void load()}>{rt("refresh")}</button>
      </div>
      {notice && <div className="reviewer-success" role="status">{rt("actionSuccess")}</div>}
      <section className="reviewer-filter-panel" aria-label={rt("queueFilters")}>
        <form className="reviewer-search-form" onSubmit={submitSearch}>
          <label className="reviewer-field reviewer-search-field"><span>{rt("search")}</span><input value={draftSearch} onChange={(event) => setDraftSearch(event.target.value)} /></label>
          <button className="reviewer-button primary" type="submit">{rt("search")}</button>
        </form>
        <div className="reviewer-filter-grid">
          <label className="reviewer-field"><span>{rt("statusFilter")}</span><select value={filters.status} onChange={(event) => update({ status: event.target.value as QueueFilters["status"], offset: 0 })}><option value="OPEN">{rt("open")}</option><option value="RESOLVED">{rt("resolved")}</option></select></label>
          <label className="reviewer-field"><span>{rt("reasonFilter")}</span><select value={filters.reason_code} onChange={(event) => update({ reason_code: event.target.value, offset: 0 })}><option value="">{rt("all")}</option>{reasonCodes.map((code) => <option key={code} value={code}>{reasonText(code, undefined, rt)}</option>)}</select></label>
          <label className="reviewer-field"><span>{rt("originFilter")}</span><select value={filters.origin} onChange={(event) => update({ origin: event.target.value, offset: 0 })}><option value="">{rt("all")}</option>{origins.map((origin) => <option key={origin} value={origin}>{rt(`origin_${origin}` as never)}</option>)}</select></label>
          <label className="reviewer-field"><span>{rt("fromDate")}</span><input type="date" value={filters.created_from.slice(0, 10)} onChange={(event) => update({ created_from: event.target.value ? `${event.target.value}T00:00:00` : "", offset: 0 })} /></label>
          <label className="reviewer-field"><span>{rt("toDate")}</span><input type="date" value={filters.created_to.slice(0, 10)} onChange={(event) => update({ created_to: event.target.value ? `${event.target.value}T23:59:59` : "", offset: 0 })} /></label>
          <label className="reviewer-field"><span>{rt("sort")}</span><select value={filters.sort} onChange={(event) => update({ sort: event.target.value as QueueFilters["sort"], offset: 0 })}><option value="created_at">{rt("sortCreated")}</option><option value="age">{rt("sortAge")}</option></select></label>
        </div>
      </section>
      {loading && !data ? <div className="reviewer-skeleton" role="status">{rt("loading")}</div> : error ? <div className="reviewer-alert" role="alert"><span>{rt(error as "loadError")}</span><button className="reviewer-link-button" type="button" onClick={() => void load()}>{rt("tryAgain")}</button></div> : items.length === 0 ? <div className="reviewer-empty" role="status">{rt("empty")}</div> : (
        <>
          <div className="reviewer-table-wrap"><table className="reviewer-table"><thead><tr>{["caseId", "clientReference", "maskedNationalId", "origin", "reasonCodes", "age", "taskStatus", "createdAt", "openCase"].map((key) => <th key={key} scope="col">{rt(key as never)}</th>)}</tr></thead><tbody>{items.map((item) => <QueueRow key={item.case_id} item={item} status={filters.status} />)}</tbody></table></div>
          <ul className="reviewer-mobile-list">{items.map((item) => <QueueRow key={`mobile-${item.case_id}`} item={item} status={filters.status} mobile />)}</ul>
          <footer className="reviewer-pagination"><span>{rt("page", { start: filters.offset + 1, end: filters.offset + items.length })}</span><button type="button" className="reviewer-button" disabled={!filters.offset} onClick={() => update({ offset: Math.max(0, filters.offset - filters.limit) })}>{rt("previous")}</button><button type="button" className="reviewer-button" disabled={items.length < filters.limit} onClick={() => update({ offset: filters.offset + filters.limit })}>{rt("next")}</button></footer>
        </>
      )}
    </section>
  );
}
