import { describe, expect, it } from "vitest";
import { logStream } from "./logStream";

describe("process log streams", () => {
  it("preserves every ONNX warning and error while removing terminal colors", () => {
    const lines: string[] = [];
    const stream = logStream((line) => lines.push(line));
    const warning = "[W:onnxruntime:aligner pid=11348, constant_folding.cc:278 onnxruntime::ConstantFolding::ApplyImpl] Could not find a CPU kernel and hence can't constant fold Mul node 'node_mul_164'";
    const first = `2026-09-25 17:23:31.4207644 ${warning}`;
    const second = `2026-09-25 17:23:31.4494659 ${warning}`;
    for (const byte of Buffer.from(`\x1b[0;93m${first}\x1b[m\n\x1b[0;93m${second}\x1b[m\n`)) {
      stream.write(Buffer.from([byte]));
    }
    stream.write(Buffer.from("[E:onnxruntime] failed\n[W:onnxruntime] another warning\n"));
    stream.end();
    expect(lines).toEqual([
      `${first}\n`,
      `${second}\n`,
      "[E:onnxruntime] failed\n",
      "[W:onnxruntime] another warning\n",
    ]);
  });

  it("preserves Japanese text and removes color sequences split across byte chunks", () => {
    const lines: string[] = [];
    const stream = logStream((line) => lines.push(line));
    for (const byte of Buffer.from("\x1b[0;93m警告\x1b[m\nReady\n")) stream.write(Buffer.from([byte]));
    stream.end();
    expect(lines).toEqual(["警告\n", "Ready\n"]);
  });

  it("keeps concurrent streams separate and flushes an unterminated final error once", () => {
    const lines: string[] = [];
    const out = logStream((line) => lines.push(`out:${line}`));
    const err = logStream((line) => lines.push(`err:${line}`));
    out.write(Buffer.from("Load"));
    err.write(Buffer.from("\x1b[31mError: failed"));
    out.write(Buffer.from("ing\n"));
    err.end();
    err.end();
    out.end();
    expect(lines).toEqual(["out:Loading\n", "err:Error: failed"]);
  });
});
