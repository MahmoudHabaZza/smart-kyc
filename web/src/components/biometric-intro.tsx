"use client";
import { useLocale } from "@/components/locale-provider";
import { messages } from "@/i18n";

type Translate = (
  key: keyof (typeof messages)["en"],
  values?: Record<string, string | number>,
) => string;

export const DEFAULT_CAPTURE_INSTRUCTIONS = [
  "CAPTURE_ONE_CLEAR_FACE_SELFIE",
  "LOOK_STRAIGHT_AT_CAMERA",
  "ENSURE_EVEN_LIGHTING",
  "REMOVE_FACE_COVERINGS",
];

export function instructionText(t: Translate, code: string): string {
  const key: keyof (typeof messages)["en"] =
    code === "LOOK_STRAIGHT_AT_CAMERA"
      ? "inst_straight"
      : code === "ENSURE_EVEN_LIGHTING"
        ? "inst_light"
        : code === "REMOVE_FACE_COVERINGS"
          ? "inst_cover"
          : "inst_face";
  return t(key);
}

export function BiometricIntro({
  instructions = [],
  busy = false,
  onStart,
}: {
  instructions?: string[];
  busy?: boolean;
  onStart: () => void;
}) {
  const { t } = useLocale();
  const codes = instructions.length ? instructions : DEFAULT_CAPTURE_INSTRUCTIONS;
  return (
    <>
      <h1>{t("selfieTitle")}</h1>
      <p>{t("selfieBody")}</p>
      <ul className="list">
        {codes.map((code) => (
          <li key={code}>{instructionText(t, code)}</li>
        ))}
      </ul>
      <button className="btn" disabled={busy} onClick={onStart}>
        {t("startSelfie")}
      </button>
    </>
  );
}
