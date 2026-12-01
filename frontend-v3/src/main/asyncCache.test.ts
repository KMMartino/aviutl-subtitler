import { afterEach, describe, expect, it, vi } from "vitest";
import { AsyncCache } from "./asyncCache";

afterEach(() => vi.useRealTimers());

describe("shared asynchronous setup", () => {
  it("shares an unfinished check across a parallel batch and expires after completion", async () => {
    vi.useFakeTimers();
    const cache = new AsyncCache<string>(1000);
    let finish!: (value: string) => void;
    const load = vi.fn(() => new Promise<string>((resolve) => { finish = resolve; }));
    const first = cache.get("python", load);
    await Promise.resolve();
    vi.advanceTimersByTime(2000);
    expect(cache.get("python", load)).toBe(first);
    expect(load).toHaveBeenCalledTimes(1);
    finish("ready");
    await first;
    expect(cache.get("python", load)).toBe(first);
    vi.advanceTimersByTime(1001);
    const next = cache.get("python", load);
    expect(next).not.toBe(first);
    await Promise.resolve();
    finish("ready");
    await next;
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("rechecks failed setup and keeps different settings separate", async () => {
    const cache = new AsyncCache<string>(1000);
    await expect(cache.get("a", async () => { throw new Error("missing"); })).rejects.toThrow("missing");
    await expect(cache.get("a", async () => "fixed")).resolves.toBe("fixed");
    await expect(cache.get("b", async () => "other")).resolves.toBe("other");
  });
});
