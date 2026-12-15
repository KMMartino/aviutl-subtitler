import { terminateProcessTree } from "./processTree";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RunRequest } from "../renderer/lib/types";

const mocks = vi.hoisted(() => ({
  spawn: vi.fn(),
  spawnSync: vi.fn(),
}));

vi.mock("node:child_process", async (importOriginal) => {
  const original = await importOriginal<typeof import("node:child_process")>();
  return { ...original, spawn: mocks.spawn, spawnSync: mocks.spawnSync };
});

vi.mock("./python", () => ({
  buildRunCommand: (_paths: unknown, _python: string, request: RunRequest) => ({
    command: "python.exe",
    args: ["fixture.py"],
    cwd: "C:/fixture",
    env: {},
    preview: "python.exe fixture.py",
    autoEdit: Boolean(request.editorialCheckpoint),
  }),
}));

import { cancelRun, shutdownActiveRun, startRun, submitBrollReview, submitSilenceReview } from "./runProcess";

class FixtureChild extends EventEmitter {
  pid = 43210;
  stdout = new PassThrough();
  stderr = new PassThrough();
  stdin = new PassThrough();
  kill = vi.fn(() => true);
}

function fixtureWindow(send = vi.fn(), destroyed = false) {
  return {
    isDestroyed: () => destroyed,
    webContents: {
      isDestroyed: () => destroyed,
      send,
    },
  };
}

const originalPlatform = process.platform;

function setPlatform(value: NodeJS.Platform): void {
  Object.defineProperty(process, "platform", { value, configurable: true });
}

describe("workflow process lifecycle", () => {
  it("batches a burst before IPC and preserves stream order and carriage returns", () => {
    vi.useFakeTimers();
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    const burst = "進捗\r100%\n".repeat(1000);
    child.stdout.emit("data", Buffer.from(burst));
    expect(send).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(40);
    expect(send).toHaveBeenCalledTimes(2);
    child.stderr.emit("data", Buffer.from("warning\n"));
    child.stdout.emit("data", Buffer.from("finished"));
    child.emit("close", 0, null);
    expect(send.mock.calls.slice(1).map(([, event]) => [event.type, event.text])).toEqual([
      ["stdout", burst], ["stderr", "warning\n"], ["stdout", "finished"], ["exit", undefined],
    ]);
    vi.useRealTimers();
  });

  it("keeps partial lines and UTF-8 in order across pipes", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    for (const byte of Buffer.from("準備\r")) child.stdout.emit("data", Buffer.from([byte]));
    child.stderr.emit("data", Buffer.from("warning"));
    child.stdout.emit("data", Buffer.from("done\n"));
    child.emit("close", 0, null);
    expect(send.mock.calls.slice(1, -1).map(([, event]) => [event.type, event.text])).toEqual([
      ["stdout", "準備\r"], ["stderr", "warning"], ["stdout", "done\n"],
    ]);
  });

  it("emits clean complete lines and flushes the last stderr message before exit", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    for (const byte of Buffer.from("\x1b[93m警告\x1b[m\n")) child.stderr.emit("data", Buffer.from([byte]));
    child.stderr.emit("data", Buffer.from("last error"));
    child.emit("close", 1, null);
    const events = send.mock.calls.map((call) => call[1]);
    expect(events.filter((event) => event.type === "stderr").map((event) => event.text)).toEqual(["警告\nlast error"]);
    expect(events.at(-1).type).toBe("exit");
  });

  it("emits auto-edit progress and treats exit code 2 as a resumable interruption", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const onFinish = vi.fn();
    const request = { editorialCheckpoint: "C:/media/checkpoint.json" } as RunRequest;
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", request, { onFinish });
    const records = [
      { status: "running", checkpoint: request.editorialCheckpoint, workspace: "C:/media/workspace" },
      { stage: "source_evidence", status: "reused" },
      { stage: "local_planning", status: "running" },
    ];
    const output = `Preflight passed.\n${records.map((record) => JSON.stringify(record)).join("\n")}`;
    child.stdout.emit("data", Buffer.from(output.slice(0, 32)));
    child.stdout.emit("data", Buffer.from(output.slice(32)));
    child.emit("close", 2, null);
    expect(send.mock.calls.slice(1).map((call) => call[1])).toEqual([
      { type: "stdout", runId, text: "Preflight passed.\n" },
      ...records.map((progress) => ({ type: "auto-edit-progress", runId, progress })),
      expect.objectContaining({ type: "exit", code: 2, cancelled: false, interrupted: true }),
    ]);
    expect(onFinish).toHaveBeenCalledWith(runId, "cancelled");
  });

  it("keeps exit code 2 as a failure for other workflows", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const onFinish = vi.fn();
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as RunRequest, { onFinish });
    child.emit("close", 2, null);
    expect(send.mock.lastCall?.[1]).not.toHaveProperty("interrupted");
    expect(onFinish).toHaveBeenCalledWith(runId, "failed");
  });

  it("emits the auto-edit export paths before a successful exit", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const request = { editorialCheckpoint: "C:/media/checkpoint.json" } as RunRequest;
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", request);
    const progress = { status: "complete", exo_path: "C:/media/output.exo", narration_exo_paths: ["C:/media/narration.exo"] };
    child.stdout.emit("data", Buffer.from(`${JSON.stringify(progress)}\n`));
    child.emit("close", 0, null);
    expect(send.mock.calls.slice(1).map((call) => call[1])).toEqual([
      { type: "auto-edit-progress", runId, progress },
      expect.objectContaining({ type: "exit", code: 0, cancelled: false }),
    ]);
  });

  beforeEach(() => {
    vi.useFakeTimers();
    mocks.spawn.mockReset();
    mocks.spawnSync.mockReset();
    setPlatform("win32");
  });

  afterEach(() => {
    shutdownActiveRun();
    vi.clearAllTimers();
    vi.useRealTimers();
    setPlatform(originalPlatform);
  });

  it("gracefully terminates a Windows tree before forcing it", () => {
    const taskkill = new EventEmitter();
    mocks.spawn.mockReturnValue(taskkill);
    const child = new FixtureChild();
    terminateProcessTree(child as never, false);
    expect(mocks.spawn).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T"],
      expect.objectContaining({ windowsHide: true }),
    );
    expect(mocks.spawnSync).not.toHaveBeenCalled();
    vi.advanceTimersByTime(3000);
    expect(mocks.spawnSync).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T", "/F"],
      expect.objectContaining({ timeout: 5000 }),
    );
  });

  it("uses forced tree termination during app shutdown", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const window = fixtureWindow();
    startRun(window as never, {} as never, "python.exe", {} as never);
    shutdownActiveRun();
    expect(mocks.spawnSync).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T", "/F"],
      expect.objectContaining({ timeout: 5000 }),
    );
    child.emit("close", null, null);
  });

  it("cancellation targets the process tree and closes streams on completion", () => {
    const child = new FixtureChild();
    const taskkill = new EventEmitter();
    mocks.spawn.mockImplementation((command: string) => (command === "taskkill" ? taskkill : child));
    const send = vi.fn();
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    cancelRun(runId);
    expect(mocks.spawn).toHaveBeenLastCalledWith(
      "taskkill",
      ["/PID", "43210", "/T"],
      expect.any(Object),
    );
    child.emit("close", 1, null);
    expect(child.stdout.destroyed).toBe(true);
    expect(child.stderr.destroyed).toBe(true);
    expect(send).toHaveBeenLastCalledWith(
      "run:event",
      expect.objectContaining({ type: "exit", runId, cancelled: true }),
    );
    vi.advanceTimersByTime(3000);
    expect(mocks.spawnSync).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T", "/F"],
      expect.objectContaining({ timeout: 5000 }),
    );
  });

  it("forces review cancellation immediately without waiting for a second attempt", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const { runId } = startRun(fixtureWindow() as never, {} as never, "python.exe", {} as never);
    cancelRun(runId, true);
    expect(mocks.spawnSync).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T", "/F"],
      expect.objectContaining({ timeout: 5000 }),
    );
    expect(mocks.spawn).toHaveBeenCalledTimes(1);
    child.emit("close", 1, null);
  });

  it("app shutdown forces a pending tree even after its Python parent closed", () => {
    const child = new FixtureChild();
    const taskkill = new EventEmitter();
    mocks.spawn.mockImplementation((command: string) => (command === "taskkill" ? taskkill : child));
    const { runId } = startRun(fixtureWindow() as never, {} as never, "python.exe", {} as never);
    cancelRun(runId);
    child.emit("close", 1, null);
    shutdownActiveRun();
    expect(mocks.spawnSync).toHaveBeenCalledWith(
      "taskkill",
      ["/PID", "43210", "/T", "/F"],
      expect.objectContaining({ timeout: 5000 }),
    );
  });

  it("waits for publication and reports a failed copy as a failed run", async () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    let reject!: (error: Error) => void;
    const pending = new Promise<void>((_resolve, fail) => { reject = fail; });
    startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never, { onFinish: () => pending });
    child.emit("close", 0, null);
    expect(send.mock.calls.some((call) => call[1].type === "exit")).toBe(false);
    reject(new Error("disk full"));
    await Promise.resolve();
    expect(send).toHaveBeenCalledWith("run:event", expect.objectContaining({ type: "error", message: "disk full" }));
    expect(send).toHaveBeenLastCalledWith("run:event", expect.objectContaining({ type: "exit", code: 1 }));
  });

  it("normalizes spawn errors and closes both output streams", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    child.emit("error", new Error("fixture spawn failure"));
    expect(send).toHaveBeenCalledWith("run:event", {
      type: "error",
      runId,
      message: "Could not start workflow process: fixture spawn failure",
    });
    expect(child.stdout.destroyed).toBe(true);
    expect(child.stderr.destroyed).toBe(true);
    expect(send).toHaveBeenLastCalledWith(
      "run:event",
      expect.objectContaining({ type: "exit", runId, code: null, signal: null }),
    );
  });

  it("ignores child error and close events after the window is destroyed", () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const window = fixtureWindow(send, true);
    startRun(window as never, {} as never, "python.exe", {} as never);
    expect(() => child.emit("error", new Error("late shutdown error"))).not.toThrow();
    expect(() => child.emit("close", 1, null)).not.toThrow();
    expect(send).not.toHaveBeenCalled();
    expect(child.stdout.destroyed).toBe(true);
    expect(child.stderr.destroyed).toBe(true);
  });

  it("parses split control records without leaking them into stdout and submits matching decisions", async () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const send = vi.fn();
    const { runId } = startRun(fixtureWindow(send) as never, {} as never, "python.exe", {} as never);
    const candidate = { id: "silence-0001", silenceStart: 2, silenceEnd: 7, cutStart: 2.5, cutEnd: 6.8, cutDuration: 4.3 };
    const line = `@@SUBUTL_EVENT@@${JSON.stringify({ type: "silence-review-required", reviewId: "review-1", candidates: [candidate] })}\n`;
    child.stdout.emit("data", Buffer.from(line.slice(0, 25)));
    child.stdout.emit("data", Buffer.from(line.slice(25)));
    expect(send).toHaveBeenCalledWith("run:event", expect.objectContaining({ type: "silence-review-required", reviewId: "review-1" }));
    expect(send).not.toHaveBeenCalledWith("run:event", expect.objectContaining({ type: "stdout", text: expect.stringContaining("SUBUTL_EVENT") }));
    const write = vi.spyOn(child.stdin, "write");
    submitSilenceReview(runId, "review-1", [{ candidateId: "silence-0001", decision: "mark_and_reject" }]);
    expect(write).toHaveBeenCalledWith(expect.stringContaining('"decision":"mark_and_reject"'));
    child.emit("close", 0, null);
  });

  it("persists an approved filename-only description before resuming B-roll planning", async () => {
    const child = new FixtureChild();
    mocks.spawn.mockReturnValue(child);
    const { runId } = startRun(fixtureWindow() as never, {} as never, "python.exe", {} as never);
    const candidate = {
      id: "broll-review-0001",
      assetId: "asset-1",
      assetPath: "C:/media/battle.mp4",
      title: "Battle",
      mediaKind: "video",
      startLine: 1,
      endLine: 2,
      sourceStartSec: 0,
      sourceEndSec: 10,
      confidence: 0.75,
      reason: "Specific title match",
      transcriptText: "The battle was difficult.",
      descriptionRequired: true,
    };
    child.stdout.emit("data", Buffer.from(`@@SUBUTL_EVENT@@${JSON.stringify({
      type: "broll-review-required",
      reviewId: "review-1",
      candidates: [candidate],
    })}\n`));
    const saveDescription = vi.fn().mockResolvedValue(undefined);
    const write = vi.spyOn(child.stdin, "write");

    await submitBrollReview(
      runId,
      "review-1",
      [{ candidateId: candidate.id, decision: "describe", description: "Battle gameplay from start to finish." }],
      saveDescription,
    );

    expect(saveDescription).toHaveBeenCalledWith("asset-1", "Battle gameplay from start to finish.");
    expect(write).toHaveBeenCalledWith(expect.stringContaining('"type":"broll-review-result"'));
    child.emit("close", 0, null);
  });
});
