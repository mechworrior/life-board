// The shared React parts of @lifeboard/api-client; Food's and Fitness's tests cover the rest.
import { dayAt, useNow } from "@lifeboard/api-client";
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("an open, visible page moves on at 04:00 by itself", () => {
  vi.useFakeTimers({ now: new Date(2026, 11, 21, 3, 59, 30) });
  const { result } = renderHook(() => dayAt(useNow()));
  expect(result.current).toBe("2026-12-20");
  act(() => void vi.advanceTimersByTime(60_000));
  expect(result.current).toBe("2026-12-21");
});
