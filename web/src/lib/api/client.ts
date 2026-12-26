import type {
  ConsentNotice,
  PersonalInfo,
  RedeemResponse,
  SessionSnapshot,
} from "./types";

const base = "/api/platform";
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public retryAfter?: number,
    public fields: Record<string, string> = {},
  ) {
    super(code);
  }
}
async function request<T>(
  path: string,
  init: RequestInit = {},
  token?: string,
): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  let response: Response;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15_000);
  try {
    response = await fetch(`${base}${path}`, {
      ...init,
      headers,
      cache: "no-store",
      signal: controller.signal,
    });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR");
  } finally {
    clearTimeout(timeout);
  }
  if (!response.ok) {
    let code = "REQUEST_ERROR";
    const fields: Record<string, string> = {};
    try {
      const body = await response.json();
      code = body?.error?.code ?? "REQUEST_ERROR";
      const details = body?.error?.details;
      const entries = Array.isArray(details)
        ? details
        : Array.isArray(details?.issues)
          ? details.issues
          : [];
      for (const issue of entries) {
        const field = issue?.field ?? issue?.loc?.at?.(-1),
          fieldCode = issue?.code;
        if (typeof field === "string" && typeof fieldCode === "string")
          fields[field] = fieldCode;
      }
    } catch {
      /* use generic code */
    }
    const retryHeader = response.headers.get("retry-after");
    const numericRetry = Number(retryHeader);
    const retryAfter = retryHeader
      ? Number.isFinite(numericRetry) && numericRetry > 0
        ? numericRetry
        : Math.max(1, Math.ceil((Date.parse(retryHeader) - Date.now()) / 1000))
      : undefined;
    throw new ApiError(response.status, code, retryAfter, fields);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
export const api = {
  redeem: (launch_token: string) =>
    request<RedeemResponse>("/client/session/redeem", {
      method: "POST",
      body: JSON.stringify({ launch_token }),
    }),
  notice: (lang: string) =>
    request<ConsentNotice>(`/client/consent-notice?lang=${lang}`),
  consent: (
    token: string,
    decision: "accepted" | "declined",
    notice_version: string,
  ) =>
    request(
      "/client/consent",
      { method: "POST", body: JSON.stringify({ decision, notice_version }) },
      token,
    ),
  session: (token: string) =>
    request<SessionSnapshot>("/client/session", {}, token),
  personal: (token: string, data: PersonalInfo, correction = false) =>
    request(
      correction ? "/client/personal-info/correction" : "/client/personal-info",
      { method: "POST", body: JSON.stringify(data) },
      token,
    ),
  idUpload: (token: string, file: Blob) => {
    const body = new FormData();
    body.set("file", file, "id-photo.jpg");
    return request("/client/id-document", { method: "POST", body }, token);
  },
  biometricStart: (token: string) =>
    request<{
      capture_instructions: string[];
      attempts_remaining: Record<string, number>;
    }>("/client/biometric/start", { method: "POST" }, token),
  selfie: (token: string, file: Blob) => {
    const body = new FormData();
    body.set("file", file, "selfie.jpg");
    return request("/client/selfie", { method: "POST", body }, token);
  },
};
