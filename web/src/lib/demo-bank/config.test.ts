import { afterEach, describe, expect, it, vi } from "vitest";
import { isDemoBankEnabled } from "./config";

function clearWarn() {
  delete (globalThis as Record<string, unknown>).__demoBankProdWarned;
}

describe("isDemoBankEnabled", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    clearWarn();
  });

  it("is off by default", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "");
    vi.stubEnv("DEMO_BANK_ENABLED", "");
    expect(isDemoBankEnabled()).toBe(false);
  });

  it("is enabled in dev with DEMO_BANK_ENABLED", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "");
    expect(isDemoBankEnabled()).toBe(true);
  });

  it("is enabled in dev with legacy NEXT_PUBLIC_DEMO_BANK", () => {
    vi.stubEnv("NODE_ENV", "test");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "true");
    vi.stubEnv("DEMO_BANK_ENABLED", "");
    expect(isDemoBankEnabled()).toBe(true);
  });

  it("is refused in production without explicit allow", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "");
    expect(isDemoBankEnabled()).toBe(false);
  });

  it("is enabled in production only with server-side opt-in and logs once", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "true");
    expect(isDemoBankEnabled()).toBe(true);
    expect(isDemoBankEnabled()).toBe(true);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0]?.[0])).toContain("demo-bank");
  });
});
