import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useDecisionPoll } from "./use-decision-poll";
import {
  readDemoBankSession,
  saveDemoBankSession,
  toOutcomeHint,
} from "./storage";

const id = "11111111-1111-4111-8111-111111111111";

describe("demo bank session storage", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it("stores session id and untrusted outcome hint without tokens, and validates ids", () => {
    expect(toOutcomeHint("verified")).toBe("verified");
    expect(toOutcomeHint("bogus")).toBeNull();
    saveDemoBankSession(id, "pending_review");
    expect(readDemoBankSession()).toEqual({
      sessionId: id,
      outcomeHint: "pending_review",
    });
    saveDemoBankSession("bad/id; drop", "not-a-hint");
    expect(readDemoBankSession().sessionId).toBe(id);
  });
});

describe("useDecisionPoll", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    Object.defineProperty(document, "visibilityState", {
      value: "visible",
      configurable: true,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("polls with 2s then 4s then 8s backoff and stops on a final decision", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("{}", { status: 404 }))
      .mockResolvedValueOnce(new Response("{}", { status: 404 }))
      .mockResolvedValueOnce(new Response("{}", { status: 404 }))
      .mockResolvedValue(
        new Response(
          JSON.stringify({
            state: "final",
            outcome: "verified",
            signatureVerified: true,
          }),
          { status: 200 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useDecisionPoll(id));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.view).toBe("pending");

    // First retry after 2s (not 1999ms).
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1999);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Second retry after 4s.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3999);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);

    // Third retry after 8s -> final decision.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(7999);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(result.current.view).toBe("verified");
    expect(result.current.signatureVerified).toBe(true);

    // Final decision stops polling completely.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("pauses polling in hidden tabs and resumes when visible again", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response("{}", { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);

    renderHook(() => useDecisionPoll(id));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    Object.defineProperty(document, "visibilityState", {
      value: "hidden",
      configurable: true,
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    Object.defineProperty(document, "visibilityState", {
      value: "visible",
      configurable: true,
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
