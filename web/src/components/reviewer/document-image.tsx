"use client";

import { useEffect, useState } from "react";
import { useLocale } from "@/components/locale-provider";
import { api } from "@/lib/api/client";
import type { ReviewDocument } from "@/lib/api/reviewer-types";

export function ReviewerDocumentImage({
  token,
  caseId,
  document,
  reviewerEmail,
}: {
  token: string;
  caseId: string;
  document: ReviewDocument;
  reviewerEmail: string;
}) {
  const { locale, rt } = useLocale();
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    setUrl(null);
    setFailed(false);
    api.reviewer.document(token, caseId, document.id)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        if (active) setUrl(objectUrl);
        else URL.revokeObjectURL(objectUrl);
      })
      .catch(() => { if (active) setFailed(true); });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [caseId, document.id, token]);

  const titleKey = document.kind === "id_front" ? "idFront" : document.kind === "selfie" ? "selfie" : "portrait";
  if (failed) return <div className="reviewer-document-failed" role="status">{rt("documentUnavailable")}</div>;
  if (!url) return <div className="reviewer-document-loading" role="status">{rt("loading")}</div>;
  return (
    <figure className="reviewer-document">
      <figcaption>{rt(titleKey)} · v{document.version}</figcaption>
      <div className="reviewer-image-stage">
        <button className="reviewer-image-open" type="button" onClick={() => setExpanded(true)} aria-label={rt(titleKey)}>
          {/* Authenticated object URL is memory-only and revoked when this tile unmounts. */}
          {/* eslint-disable-next-line @next/next/no-img-element -- blob: URL from authenticated reviewer API; next/image cannot optimize in-memory blobs */}
          <img src={url} alt={rt(titleKey)} draggable={false} onDragStart={(event) => event.preventDefault()} referrerPolicy="no-referrer" onError={() => setFailed(true)} />
        </button>
        <span className="reviewer-image-watermark">{rt("emailWatermark", { email: reviewerEmail })}<br />{new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(new Date())}</span>
      </div>
      {expanded && (
        <div className="reviewer-lightbox" role="dialog" aria-modal="true" aria-label={rt(titleKey)} onClick={() => setExpanded(false)}>
          <div className="reviewer-lightbox-content" onClick={(event) => event.stopPropagation()}>
            <header><strong>{rt(titleKey)}</strong><button className="reviewer-button" type="button" onClick={() => setExpanded(false)}>{rt("close")}</button></header>
            <div className="reviewer-zoom-controls">
              <button className="reviewer-button" type="button" aria-label={rt("zoomOut")} onClick={() => setZoom((value) => Math.max(1, value - 0.25))}>−</button>
              <button className="reviewer-button" type="button" aria-label={rt("zoomIn")} onClick={() => setZoom((value) => Math.min(3, value + 0.25))}>+</button>
            </div>
            <div className="reviewer-lightbox-image">
              {/* eslint-disable-next-line @next/next/no-img-element -- blob: URL from authenticated reviewer API; next/image cannot optimize in-memory blobs */}
              <img src={url} alt={rt(titleKey)} draggable={false} style={{ transform: `scale(${zoom})` }} onDragStart={(event) => event.preventDefault()} referrerPolicy="no-referrer" onError={() => setFailed(true)} />
            </div>
          </div>
        </div>
      )}
    </figure>
  );
}
