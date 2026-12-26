"use client";
import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import type { PersonalInfo } from "@/lib/api/types";
import { normalizeDigits, validateNationalId } from "@/lib/flow/national-id";
import { useLocale } from "./locale-provider";
type Props = {
  initial: PersonalInfo;
  onSubmit: (data: PersonalInfo) => void;
  busy: boolean;
  serverFields?: Record<string, string>;
};
export function PersonalInfoForm({
  initial,
  onSubmit,
  busy,
  serverFields = {},
}: Props) {
  const { t } = useLocale();
  const validDob = (value: string) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const date = new Date(`${value}T00:00:00Z`);
    if (
      Number.isNaN(date.valueOf()) ||
      date.toISOString().slice(0, 10) !== value
    )
      return false;
    const today = new Date();
    let age = today.getUTCFullYear() - date.getUTCFullYear();
    if (
      today.getUTCMonth() < date.getUTCMonth() ||
      (today.getUTCMonth() === date.getUTCMonth() &&
        today.getUTCDate() < date.getUTCDate())
    )
      age--;
    return date <= new Date() && age >= 18;
  };
  const schema = z
    .object({
      full_name: z
        .string()
        .trim()
        .min(2, "name")
        .max(120, "name")
        .regex(/^[\p{L}\s.'’\-]+$/u, "name"),
      date_of_birth: z.string().min(1, "dobError").refine(validDob, "dobError"),
      address: z
        .string()
        .trim()
        .min(5, "addressError")
        .max(300, "addressError"),
      national_id: z.string().length(14, "idError"),
      gender: z.enum(["male", "female"]),
    })
    .superRefine((value, ctx) => {
      const issue = validateNationalId(
        value.national_id,
        value.date_of_birth,
        value.gender,
      );
      if (issue && issue !== "age")
        ctx.addIssue({
          code: "custom",
          path: ["national_id"],
          message: "idError",
        });
    });
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<PersonalInfo>({
    resolver: zodResolver(schema),
    defaultValues: initial,
  });
  useEffect(() => {
    reset(initial);
  }, [initial, reset]);
  const labels = {
    full_name: "fullName",
    date_of_birth: "dob",
    address: "address",
    national_id: "nationalId",
  } as const;
  const fieldError = (field: keyof PersonalInfo) => {
    const code = serverFields[field];
    if (code) {
      if (code.startsWith("NAME_")) return "name";
      if (code.startsWith("DOB_")) return "dobError";
      if (code.startsWith("ADDRESS_")) return "addressError";
      if (code === "GENDER_FORMAT") return "genderError";
      if (code.startsWith("NATIONAL_ID_") || code === "INVALID_NATIONAL_ID")
        return "idError";
    }
    return errors[field]?.message as
      keyof typeof import("@/i18n").messages.en | undefined;
  };
  return (
    <form className="stack" onSubmit={handleSubmit(onSubmit)}>
      {(Object.keys(labels) as (keyof typeof labels)[]).map((field) => {
        const error = fieldError(field);
        const binding = register(
          field,
          field === "national_id"
            ? {
                setValueAs: (value) =>
                  typeof value === "string" ? normalizeDigits(value) : value,
              }
            : {},
        );
        return (
          <div className="field" key={field}>
            <label htmlFor={field}>{t(labels[field])}</label>
            <input
              id={field}
              type={field === "date_of_birth" ? "date" : "text"}
              inputMode={field === "national_id" ? "numeric" : undefined}
              autoComplete={
                field === "full_name"
                  ? "name"
                  : field === "address"
                    ? "street-address"
                    : "off"
              }
              aria-invalid={!!error}
              aria-describedby={error ? `${field}-error` : undefined}
              {...binding}
            />
            {error && (
              <span id={`${field}-error`} className="error">
                {t(error)}
              </span>
            )}
          </div>
        );
      })}
      <div className="field">
        <label htmlFor="gender">{t("gender")}</label>
        <select id="gender" {...register("gender")}>
          <option value="male">{t("male")}</option>
          <option value="female">{t("female")}</option>
        </select>
      </div>
      <button className="btn" type="submit" disabled={busy}>
        {t("continue")}
      </button>
    </form>
  );
}
