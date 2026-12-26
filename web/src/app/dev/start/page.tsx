"use client";
import { useState } from "react";
import { useLocale } from "@/components/locale-provider";
export default function DevStart() {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const { t } = useLocale();
  if (
    process.env.NODE_ENV === "production" ||
    process.env.NEXT_PUBLIC_DEV_TOOLS !== "true"
  )
    return (
      <main>
        <section className="card">
          <h1>{t("notFoundTitle")}</h1>
        </section>
      </main>
    );
  return (
    <main>
      <section className="card">
        <h1>{t("devTitle")}</h1>
        <p>{t("devBody")}</p>
        <button
          className="btn"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              const response = await fetch("/api/dev-applications", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({}),
              });
              if (!response.ok) {
                setError(t("devError"));
                return;
              }
              const result = await response.json();
              const launch = result.launch_url ?? result.url;
              if (typeof launch !== "string") {
                setError(t("devNoLaunch"));
                return;
              }
              location.assign(launch);
            } catch {
              setError(t("devError"));
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? t("devBusy") : t("devStart")}
        </button>
        {error && <p role="alert">{error}</p>}
      </section>
    </main>
  );
}
