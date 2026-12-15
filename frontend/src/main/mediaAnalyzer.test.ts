import { EventEmitter } from "node:events";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const children: FakeChild[] = [];
vi.mock("node:child_process", () => ({
  spawn: vi.fn(() => {
    const child = new FakeChild();
    children.push(child);
    return child;
  }),
}));
vi.mock("./ffmpegManager", () => ({ resolveFfmpegCommand: (name: string) => name }));

import { classifyFrameRate, MediaAnalysisCoordinator, parseFrameRate, runBounded } from "./mediaAnalyzer";

class FakeChild extends EventEmitter {
  stdout = new EventEmitter();
  stderr = new EventEmitter();
  killed = false;
  kill(): boolean { this.killed = true; return true; }
}

beforeEach(() => { children.splice(0); });
afterEach(() => { vi.useRealTimers(); });

describe("bounded media process", () => {
  it("terminates when superseded", async () => {
    const controller = new AbortController();
    const result = runBounded("ffprobe", [], 100, controller.signal);
    controller.abort();
    await expect(result).rejects.toMatchObject({ name: "AbortError" });
    expect(children[0].killed).toBe(true);
  });

  it("terminates when output exceeds its bound", async () => {
    const result = runBounded("ffprobe", [], 3);
    children[0].stdout.emit("data", Buffer.from("four"));
    await expect(result).rejects.toThrow(/output exceeded/);
    expect(children[0].killed).toBe(true);
  });

  it("returns bounded successful output", async () => {
    const result = runBounded("ffprobe", [], 100);
    children[0].stdout.emit("data", Buffer.from("{}"));
    children[0].emit("close", 0);
    await expect(result).resolves.toBe("{}");
  });

  it("terminates a probe that exceeds its deadline", async () => {
    vi.useFakeTimers();
    const result = runBounded("ffprobe", [], 100);
    const assertion = expect(result).rejects.toThrow(/timed out/);
    await vi.runAllTimersAsync();
    await assertion;
    expect(children[0].killed).toBe(true);
  });

  it("aborts a stale probe when a newer analysis starts", async () => {
    const coordinator = new MediaAnalysisCoordinator();
    const first = coordinator.analyze("C:\\first.mp4");
    const firstAssertion = expect(first).rejects.toMatchObject({ name: "AbortError" });
    await Promise.resolve();
    const second = coordinator.analyze("C:\\second.mp4");
    const secondAssertion = expect(second).rejects.toMatchObject({ name: "AbortError" });
    expect(children[0].killed).toBe(true);
    await Promise.resolve();
    coordinator.cancel();
    await firstAssertion;
    await secondAssertion;
    expect(children[1].killed).toBe(true);
  });

  it("shares a single Moments probe across visual and speech slots", async () => {
    const coordinator = new MediaAnalysisCoordinator();
    const video = coordinator.analyze("game", "visual");
    const speech = coordinator.analyze("game", "speech");
    await Promise.resolve();
    expect(children).toHaveLength(1);
    complete(0);
    expect(await speech).toBe(await video);
  });

  it("runs paired recordings together and queues a third source", async () => {
    const coordinator = new MediaAnalysisCoordinator();
    const game = coordinator.analyze("game", "visual");
    const face = coordinator.analyze("face", "speech");
    const other = coordinator.analyze("other", "drawer");
    await Promise.resolve();
    expect(children).toHaveLength(2);
    complete(1);
    await face;
    await Promise.resolve();
    expect(children).toHaveLength(3);
    complete(0);
    complete(2);
    await Promise.all([game, other]);
  });

  it("only supersedes the changing slot of a shared probe", async () => {
    const coordinator = new MediaAnalysisCoordinator();
    const game = coordinator.analyze("game", "visual");
    const old = coordinator.analyze("game", "speech");
    const face = coordinator.analyze("face", "speech");
    await expect(old).rejects.toMatchObject({name:"AbortError"});
    expect(children[0].killed).toBe(false);
    complete(0);
    complete(1);
    await Promise.all([game, face]);
  });
});

function complete(index: number) {
  children[index].stdout.emit("data", Buffer.from("{}"));
  children[index].emit("close", 0);
}

describe("frame-rate metadata", () => {
  it("parses rational rates", () => {
    expect(parseFrameRate("60000/1001")).toBeCloseTo(59.94, 2);
    expect(parseFrameRate("0/0")).toBeNull();
  });

  it("classifies equal, differing, and missing rates", () => {
    expect(classifyFrameRate(60, 60)).toBe("reported-cfr");
    expect(classifyFrameRate(59.94, 60)).toBe("possible-vfr");
    expect(classifyFrameRate(null, 60)).toBe("unknown");
  });
});
