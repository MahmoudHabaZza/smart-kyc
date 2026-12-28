import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useInactivityLogout } from "./use-inactivity-logout";

describe("reviewer inactivity logout", () => {
  afterEach(() => vi.useRealTimers());

  it("expires after inactivity and resets on activity", () => {
    vi.useFakeTimers();
    const onExpire = vi.fn();
    renderHook(() => useInactivityLogout(true, onExpire, 1000));
    act(() => vi.advanceTimersByTime(700));
    act(() => document.dispatchEvent(new KeyboardEvent("keydown")));
    act(() => vi.advanceTimersByTime(700));
    expect(onExpire).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(300));
    expect(onExpire).toHaveBeenCalledTimes(1);
  });
});
