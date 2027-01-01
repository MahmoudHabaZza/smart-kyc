import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

vi.mock("@/components/demo-bank/home", () => ({
  DemoBankHome: () => <div data-testid="demo-bank-home" />,
}));

import DemoBankPage from "./page";
import ReturnPage from "../return/page";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("demo bank pages server-side opt-in", () => {
  it("returns 404 in dev when disabled", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("DEMO_BANK_ENABLED", "false");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    expect(() => DemoBankPage()).toThrow("NEXT_NOT_FOUND");
    expect(() => ReturnPage()).toThrow("NEXT_NOT_FOUND");
  });

  it("renders in dev when DEMO_BANK_ENABLED=true", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    expect(() => DemoBankPage()).not.toThrow();
    expect(() => ReturnPage()).not.toThrow();
  });

  it("returns 404 in production without allow opt-in, renders with it", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DEMO_BANK_ENABLED", "true");
    vi.stubEnv("NEXT_PUBLIC_DEMO_BANK", "false");
    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "false");
    expect(() => DemoBankPage()).toThrow("NEXT_NOT_FOUND");
    expect(() => ReturnPage()).toThrow("NEXT_NOT_FOUND");

    vi.stubEnv("DEMO_BANK_ALLOW_PRODUCTION", "true");
    expect(() => DemoBankPage()).not.toThrow();
    expect(() => ReturnPage()).not.toThrow();
  });
});
