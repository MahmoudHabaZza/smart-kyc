"use client";

import { Bell } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api/client";
import type { ReviewNotificationsResponse } from "@/lib/api/reviewer-types";
import { useReviewerAuth } from "./auth";
import { useLocale } from "@/components/locale-provider";

export function ReviewerNotifications() {
  const { token } = useReviewerAuth();
  const { locale, rt } = useLocale();
  const router = useRouter();
  const [items, setItems] = useState<ReviewNotificationsResponse["items"]>([]);
  const [open, setOpen] = useState(false);
  const [toast, setToast] = useState(false);
  const known = useRef<Set<string> | null>(null);

  const poll = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      const result = await api.reviewer.notifications(token);
      const unread = result.items.filter((item) => !item.read);
      if (known.current && unread.some((item) => !known.current?.has(item.id))) {
        setToast(true);
        window.setTimeout(() => setToast(false), 5000);
      }
      known.current = new Set(result.items.map((item) => item.id));
      setItems(result.items);
    } catch {
      // The page-level auth handler owns expired-session navigation.
    }
  }, [token]);

  useEffect(() => {
    void poll();
    const interval = window.setInterval(() => void poll(), 15_000);
    const visibility = () => {
      if (document.visibilityState === "visible") void poll();
    };
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [poll]);

  const unreadCount = items.filter((item) => !item.read).length;
  async function openCase(item: (typeof items)[number]) {
    try {
      await api.reviewer.markNotificationRead(token, item.id);
      setItems((current) => current.map((row) => row.id === item.id ? { ...row, read: true } : row));
    } finally {
      setOpen(false);
      router.push(`/${locale}/reviewer/cases/${encodeURIComponent(item.case_id)}`);
    }
  }
  async function markAllRead() {
    await api.reviewer.markAllNotificationsRead(token);
    setItems((current) => current.map((item) => ({ ...item, read: true })));
  }

  return (
    <div className="reviewer-notification-wrap">
      <button
        className="reviewer-icon-button"
        type="button"
        aria-label={`${rt("notifications")}${unreadCount ? ` (${unreadCount})` : ""}`}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <Bell aria-hidden="true" />
        {unreadCount > 0 && <span className="reviewer-badge">{unreadCount}</span>}
      </button>
      {open && (
        <section className="reviewer-notification-menu" aria-label={rt("notifications")}>
          <header className="reviewer-menu-heading">
            <h2>{rt("notifications")}</h2>
            <button type="button" className="reviewer-link-button" onClick={() => void markAllRead()}>
              {rt("markAllRead")}
            </button>
          </header>
          {items.length === 0 ? <p>{rt("noNotifications")}</p> : (
            <ul className="reviewer-notification-list">
              {items.map((item) => (
                <li key={item.id}>
                  <button type="button" onClick={() => void openCase(item)}>
                    <span>{rt(`origin_${item.origin}` as never)}</span>
                    <small>{new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(item.created_at))}</small>
                    {!item.read && <span className="reviewer-unread-dot" aria-label={rt("unread")} />}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      <div className="reviewer-toast" aria-live="polite">{toast ? rt("newNotification") : ""}</div>
    </div>
  );
}
