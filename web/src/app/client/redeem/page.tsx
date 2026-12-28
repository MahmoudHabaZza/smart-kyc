"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Camera,
  CircleHelp,
  LoaderCircle,
  ShieldCheck,
  Upload,
  WifiOff,
} from "lucide-react";
import { useLocale } from "@/components/locale-provider";
import { api, ApiError } from "@/lib/api/client";
import type {
  ConsentNotice,
  PersonalInfo,
  SessionSnapshot,
} from "@/lib/api/types";
import { useSession } from "@/lib/flow/use-session";
import { deriveScreen } from "@/lib/flow/derive-screen";
import { errorKey } from "@/lib/errors";
import { downscaleImage } from "@/lib/image";
import { motion } from "framer-motion";
import { PersonalInfoForm } from "@/components/personal-info-form";
import {
  BiometricIntro,
  DEFAULT_CAPTURE_INSTRUCTIONS,
  instructionText,
} from "@/components/biometric-intro";
import Image from "next/image";
import { useQueryClient } from "@tanstack/react-query";

const empty: PersonalInfo = {
  full_name: "",
  date_of_birth: "",
  address: "",
  national_id: "",
  gender: "male",
};
function safeReturnUrl(snapshot?: SessionSnapshot | null) {
  const candidate = snapshot?.redirect?.redirect_url ?? snapshot?.return_url;
  if (!candidate) return null;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "https:" && parsed.hostname !== "localhost")
      return null;
    return parsed;
  } catch {
    return null;
  }
}
function ProgressView() {
  const { t } = useLocale();
  return (
    <>
      <div className="eyebrow">{t("processingTitle")}</div>
      <h1>{t("processingTitle")}</h1>
      <p>{t("processingBody")}</p>
      <ul className="list">
        <li>{t("stepId")}</li>
        <li>{t("stepFace")}</li>
        <li>{t("stepFinal")}</li>
      </ul>
      <div
        className="progress"
        role="progressbar"
        aria-label={t("processingTitle")}
      >
        <span style={{ width: "66%" }} />
      </div>
    </>
  );
}

const redeemedLaunchTokens = new Set<string>();

export default function RedeemPage() {
  const { locale, setLocale, t } = useLocale();
  const queryClient = useQueryClient();
  const [token, setToken] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null);
  const { session: polled, error: pollError } = useSession(token);
  useEffect(() => {
    if (polled) setSnapshot(polled);
  }, [polled]);
  const [notice, setNotice] = useState<ConsentNotice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [launchBad, setLaunchBad] = useState(false);
  const [retrySeconds, setRetrySeconds] = useState<number | undefined>();
  const [form, setForm] = useState<PersonalInfo>(empty);
  const [serverFields, setServerFields] = useState<Record<string, string>>({});
  const [photo, setPhoto] = useState<Blob | null>(null);
  const [photoUrl, setPhotoUrl] = useState("");
  const [uploadPct, setUploadPct] = useState(0);
  const [cameraError, setCameraError] = useState(false);
  const [instructions, setInstructions] = useState<string[]>([]);
  const [cameraReady, setCameraReady] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const bioStartPending = useRef(false);
  const [offline, setOffline] = useState(false);
  const panel = useRef<HTMLElement>(null);
  const screen = deriveScreen(snapshot);
  const stopCamera = useCallback(() => {
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
    setCameraReady(false);
  }, []);
  useEffect(
    () => () => {
      stopCamera();
      if (photoUrl) URL.revokeObjectURL(photoUrl);
    },
    [stopCamera, photoUrl],
  );
  useEffect(() => () => stopCamera(), [screen, stopCamera]);
  useEffect(() => {
    panel.current?.focus();
    if (
      ["verified", "rejected", "review", "cancelled", "expired"].includes(
        screen,
      )
    ) {
      sessionStorage.removeItem("client-token");
      sessionStorage.removeItem("client-session-id");
    }
  }, [screen]);
  useEffect(() => {
    const online = () => setOffline(false),
      off = () => setOffline(true);
    window.addEventListener("online", online);
    window.addEventListener("offline", off);
    setOffline(!navigator.onLine);
    return () => {
      window.removeEventListener("online", online);
      window.removeEventListener("offline", off);
    };
  }, []);
  useEffect(() => {
    let live = true;
    const params = new URLSearchParams(location.search);
    const launch = params.get("token") ?? params.get("launch_token");
    history.replaceState(null, "", location.pathname);
    const existing = sessionStorage.getItem("client-token");
    if (existing) {
      if (live) setToken(existing);
      return () => {
        live = false;
      };
    }
    if (!launch) {
      setLaunchBad(true);
      return () => {
        live = false;
      };
    }
    if (redeemedLaunchTokens.has(launch)) {
      return () => {
        live = false;
      };
    }
    redeemedLaunchTokens.add(launch);
    setBusy(true);
    api
      .redeem(launch)
      .then((result) => {
        if (!live) return;
        sessionStorage.setItem("client-token", result.access_token);
        sessionStorage.setItem("client-session-id", result.session_id);
        setToken(result.access_token);
      })
      .catch((err) => {
        if (live) setLaunchBad(true);
        const code = (err as ApiError).code;
        if (code !== "SESSION_CONSUMED" && code !== "SESSION_EXPIRED") {
          redeemedLaunchTokens.delete(launch);
        }
      })
      .finally(() => {
        if (live) setBusy(false);
      });
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (!token) return;
    api
      .notice(locale)
      .then(setNotice)
      .catch(() => setError("offline"));
  }, [token, locale]);
  useEffect(() => {
    if (pollError) {
      const key = errorKey(
        (pollError as ApiError).code,
        (pollError as ApiError).status,
      );
      if (key === "expired") setError("expired");
      else setError(key);
    }
  }, [pollError]);
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    setRetrySeconds(undefined);
    setServerFields({});
    try {
      await work();
      if (token) {
        const next = await api.session(token);
        setSnapshot(next);
        queryClient.setQueryData(["client-session", token], next);
      }
    } catch (e) {
      const err = e as ApiError;
      setError(errorKey(err.code, err.status));
      setRetrySeconds(err.retryAfter);
      setServerFields(err.fields);
    } finally {
      setBusy(false);
    }
  };
  const onConsent = (decision: "accepted" | "declined") =>
    notice &&
    token &&
    void act(() => api.consent(token, decision, notice.version));
  const onPersonal = (data: PersonalInfo, correction = false) => {
    if (!token) return;
    setForm(data);
    void act(() => api.personal(token, data, correction));
  };
  const chooseFile = async (file?: File) => {
    if (!file) return;
    setError("");
    try {
      const blob = await downscaleImage(file);
      if (photoUrl) URL.revokeObjectURL(photoUrl);
      setPhoto(blob);
      setPhotoUrl(URL.createObjectURL(blob));
      setUploadPct(0);
    } catch {
      setError("imageError");
    }
  };
  const startCamera = async () => {
    try {
      stopCamera();
      stream.current = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode:
            screen === "selfie" || screen === "selfieRetry"
              ? "user"
              : "environment",
        },
        audio: false,
      });
      if (video.current) video.current.srcObject = stream.current;
      setCameraReady(true);
      setCameraError(false);
    } catch {
      setCameraError(true);
    }
  };
  const capture = async () => {
    const node = video.current;
    if (!node) return;
    const canvas = document.createElement("canvas");
    canvas.width = node.videoWidth;
    canvas.height = node.videoHeight;
    canvas.getContext("2d")?.drawImage(node, 0, 0);
    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", 0.92),
    );
    if (blob)
      await chooseFile(new File([blob], "capture.jpg", { type: "image/jpeg" }));
    stopCamera();
  };
  const upload = async (kind: "id" | "selfie") => {
    if (!photo || !token) return;
    setUploadPct(15);
    await act(async () => {
      setUploadPct(55);
      if (kind === "id") await api.idUpload(token, photo);
      else await api.selfie(token, photo);
      setUploadPct(100);
      setPhoto(null);
      if (photoUrl) URL.revokeObjectURL(photoUrl);
      setPhotoUrl("");
    });
  };
  const beginBio = () => {
    if (!token || bioStartPending.current) return;
    bioStartPending.current = true;
    void act(async () => {
      try {
        const result = await api.biometricStart(token);
        setInstructions(result.capture_instructions);
      } catch (err) {
        // Idempotent endpoint: allow retry on network or generic failure.
        bioStartPending.current = false;
        throw err;
      }
    });
  };
  const returnToBank = () => {
    const target = safeReturnUrl(snapshot);
    if (!target) return;
    target.searchParams.set("session_id", snapshot!.session_id);
    const outcome =
      screen === "verified"
        ? "verified"
        : screen === "rejected"
          ? "rejected"
          : screen === "review"
            ? "pending_review"
            : screen === "cancelled"
              ? "cancelled"
              : "cancelled";
    target.searchParams.set("outcome", outcome);
    location.assign(target.toString());
  };
  const fieldName = (field: string) => {
    const keys: Record<
      string,
      | "field_full_name"
      | "field_date_of_birth"
      | "field_address"
      | "field_national_id"
    > = {
      full_name: "field_full_name",
      date_of_birth: "field_date_of_birth",
      address: "field_address",
      national_id: "field_national_id",
    };
    return keys[field] ? t(keys[field]) : "";
  };
  const captureView = (kind: "id" | "selfie") => (
    <div className="stack">
      <div
        className="camera"
        aria-label={kind === "id" ? t("idTitle") : t("selfieTitle")}
      >
        {photoUrl ? (
          <Image
            src={photoUrl}
            alt={kind === "id" ? t("idTitle") : t("selfieTitle")}
            fill
            unoptimized
            sizes="(max-width: 600px) 100vw, 600px"
            style={{ objectFit: "cover" }}
          />
        ) : (
          <>
            <video ref={video} autoPlay playsInline muted />
            <div className={`cameraGuide ${kind === "selfie" ? "oval" : ""}`} />
          </>
        )}
      </div>
      {cameraError && <p role="status">{t("cameraFallback")}</p>}
      {cameraError && (
        <button
          className="btn secondary"
          onClick={() => fileInput.current?.click()}
        >
          {t("chooseFile")}
        </button>
      )}
      <input
        ref={fileInput}
        className="sr"
        type="file"
        accept="image/*"
        capture={kind === "id" ? "environment" : "user"}
        onChange={(e) => void chooseFile(e.target.files?.[0])}
      />
      {photoUrl ? (
        <div className="actions">
          <button
            className="btn secondary"
            onClick={() => {
              setPhoto(null);
              setPhotoUrl("");
              void startCamera();
            }}
          >
            {t("retake")}
          </button>
          <button
            className="btn"
            onClick={() => void upload(kind)}
            disabled={busy}
          >
            {t("upload")}
          </button>
        </div>
      ) : (
        <div className="actions">
          <button className="btn" onClick={() => void startCamera()}>
            <Camera size={18} /> {t("cameraStart")}
          </button>
          {cameraReady && (
            <button className="btn secondary" onClick={() => void capture()}>
              {t("capture")}
            </button>
          )}
          <button
            className="btn secondary"
            onClick={() => fileInput.current?.click()}
          >
            <Upload size={18} /> {t("chooseFile")}
          </button>
        </div>
      )}
      {busy && (
        <div>
          <p aria-live="polite">
            {t("uploadProgress", { percent: uploadPct })}
          </p>
          <div className="progress">
            <span style={{ width: `${uploadPct}%` }} />
          </div>
        </div>
      )}
    </div>
  );

  let body: React.ReactNode;
  if (busy && !snapshot)
    body = (
      <>
        <LoaderCircle className="animate-spin" />
        <h1>{t("noticeLoading")}</h1>
      </>
    );
  else if (launchBad)
    body = (
      <>
        <CircleHelp />
        <h1>{t("expiredTitle")}</h1>
        <p>{t("expiredBody")}</p>
      </>
    );
  else if (error === "expired" || screen === "expired")
    body = (
      <>
        <h1>{t("expiredTitle")}</h1>
        <p>{t("expiredBody")}</p>
        {snapshot && (
          <button className="btn" onClick={returnToBank}>
            {t("returnBank")}
          </button>
        )}
      </>
    );
  else if (screen === "consent")
    body = (
      <>
        <span className="eyebrow">{t("consentTitle")}</span>
        <h1>{t("welcome")}</h1>
        <p>{t("welcomeBody")}</p>
        {notice ? (
          <>
            <div className="notice" tabIndex={0}>
              {notice.text}
            </div>
            <p>{t("version", { version: notice.version })}</p>
            <div className="actions">
              <button className="btn" onClick={() => onConsent("accepted")}>
                {t("accept")}
              </button>
              <button
                className="btn danger"
                onClick={() => onConsent("declined")}
              >
                {t("decline")}
              </button>
            </div>
          </>
        ) : (
          <p>{t("noticeLoading")}</p>
        )}
      </>
    );
  else if (screen === "personal")
    body = (
      <>
        <h1>{t("personalTitle")}</h1>
        <p>{t("personalBody")}</p>
        <PersonalInfoForm
          initial={form}
          onSubmit={(data) => onPersonal(data)}
          busy={busy}
          serverFields={serverFields}
        />
      </>
    );
  else if (screen === "correction")
    body = (
      <>
        <h1>{t("correctionTitle")}</h1>
        <p>
          {(snapshot?.id_mismatched_fields ?? [])
            .map(fieldName)
            .filter(Boolean)
            .join(", ")}
        </p>
        <PersonalInfoForm
          initial={form}
          onSubmit={(data) => onPersonal(data, true)}
          busy={busy}
          serverFields={serverFields}
        />
      </>
    );
  else if (screen === "id" || screen === "idRetry")
    body = (
      <>
        <h1>{screen === "idRetry" ? t("idRetryTitle") : t("idTitle")}</h1>
        <p>{t("idBody")}</p>
        {screen === "idRetry" && (
          <p>
            {t("attempts", {
              count:
                snapshot?.retry_counters_remaining?.file_upload ??
                snapshot?.total_uploads_remaining ??
                0,
            })}
          </p>
        )}
        {captureView("id")}
      </>
    );
  else if (screen === "biometricStart")
    body = (
      <BiometricIntro
        instructions={instructions}
        busy={busy}
        onStart={beginBio}
      />
    );
  else if (screen === "selfie" || screen === "selfieRetry")
    body = (
      <>
        <h1>
          {screen === "selfieRetry" ? t("selfieRetryTitle") : t("selfieTitle")}
        </h1>
        <p>{t("selfieBody")}</p>
        {screen === "selfieRetry" && (
          <p>
            {t("attempts", {
              count:
                snapshot?.biometric_attempts_remaining?.selfie_quality ?? 0,
            })}
          </p>
        )}
        <ul className="list">
          {(instructions.length ? instructions : DEFAULT_CAPTURE_INSTRUCTIONS).map(
            (code) => (
              <li key={code}>{instructionText(t, code)}</li>
            ),
          )}
        </ul>
        {screen === "selfie" && !instructions.length ? (
          <button className="btn" disabled={busy} onClick={beginBio}>
            {t("startSelfie")}
          </button>
        ) : (
          captureView("selfie")
        )}
      </>
    );
  else if (screen === "processing") body = <ProgressView />;
  else if (
    screen === "verified" ||
    screen === "rejected" ||
    screen === "review" ||
    screen === "cancelled"
  ) {
    const key = screen;
    body = (
      <>
        <ShieldCheck />
        <h1>
          {t(
            key === "verified"
              ? "verifiedTitle"
              : key === "rejected"
                ? "rejectedTitle"
                : key === "review"
                  ? "reviewTitle"
                  : "cancelledTitle",
          )}
        </h1>
        <p>
          {t(
            key === "verified"
              ? "verifiedBody"
              : key === "rejected"
                ? "rejectedBody"
                : key === "review"
                  ? "reviewBody"
                  : "cancelledBody",
          )}
        </p>
        <button
          className="btn"
          onClick={returnToBank}
          disabled={!safeReturnUrl(snapshot)}
        >
          {t("returnBank")}
        </button>
      </>
    );
  } else
    body = (
      <>
        <h1>{t("unknownTitle")}</h1>
        <p>{t("contactBank")}</p>
      </>
    );
  const messageKey = error && error !== "expired" ? error : "";
  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">{t("brand")}</span>
        <button
          className="lang"
          onClick={() => setLocale(locale === "ar" ? "en" : "ar")}
          aria-label={t("language")}
        >
          {t("language")}
        </button>
      </header>
      <main>
        <motion.section
          ref={panel}
          tabIndex={-1}
          key={screen}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.18 }}
          className="card"
          aria-live="polite"
        >
          {offline && (
            <div className="banner" role="status">
              <WifiOff size={16} /> {t("offlineBanner")}
            </div>
          )}
          {messageKey && (
            <div role="alert" className="banner">
              <span className="error">
                {messageKey === "rate"
                  ? t("rate", { seconds: retrySeconds ?? 1 })
                  : t(messageKey as "generic")}
              </span>{" "}
              <button
                className="btn secondary"
                onClick={() => location.reload()}
              >
                {t("retry")}
              </button>
            </div>
          )}
          {body}
        </motion.section>
      </main>
      <footer className="footer">{t("help")}</footer>
    </div>
  );
}
