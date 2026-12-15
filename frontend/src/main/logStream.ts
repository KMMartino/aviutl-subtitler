import { StringDecoder } from "node:string_decoder";
import { stripVTControlCharacters } from "node:util";

/** Decode before splitting: both UTF-8 characters and color codes can span chunks. */
export function logStream(onLine: (line: string) => void, plain?: {
  controlPrefix: string;
  write(text: string): void;
}) {
  const decoder = new StringDecoder("utf8");
  let pending = "";
  let continuingText = false;
  function emit(line: string) {
    const text = stripVTControlCharacters(line);
    if (continuingText && plain) plain.write(text);
    else onLine(text);
    continuingText = false;
  }
  function drain() {
    let newline = pending.indexOf("\n");
    while (newline >= 0) {
      emit(pending.slice(0, newline + 1));
      pending = pending.slice(newline + 1);
      newline = pending.indexOf("\n");
    }
  }
  return {
    write(chunk: Buffer) {
      pending += decoder.write(chunk);
      drain();
      // Ordinary output (including CR progress) may interleave with the other
      // pipe before a newline. Hold possible controls and split ANSI escapes.
      if (!plain || !pending || pending.includes("\x1b") || pending.includes("\x9b")) return;
      const prefix = plain.controlPrefix;
      if (!continuingText && prefix && (prefix.startsWith(pending) || pending.startsWith(prefix))) return;
      plain.write(pending);
      continuingText = true;
      pending = "";
    },
    end() {
      pending += decoder.end();
      drain();
      if (pending) emit(pending);
      pending = "";
    },
  };
}

type Channel = "stdout" | "stderr";

/** Batch adjacent records only. A channel change or control record is an ordering barrier. */
export function batchLogs(send: (type: Channel, text: string) => void) {
  const limit = 64 * 1024;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let channel: Channel = "stdout";
  let pending = "";
  function flush() {
    if (timer) clearTimeout(timer);
    timer = undefined;
    if (pending) send(channel, pending);
    pending = "";
  }
  return {
    flush,
    write(type: Channel, text: string) {
      if (channel !== type || pending.length + text.length > limit) flush();
      channel = type;
      while (text.length >= limit) {
        // Keep surrogate pairs intact even when one line exceeds the budget.
        const cut = /[\uD800-\uDBFF]/.test(text[limit - 1]) ? limit - 1 : limit;
        send(type, text.slice(0, cut));
        text = text.slice(cut);
      }
      pending += text;
      if (pending.length >= limit) flush();
      else if (pending) timer ??= setTimeout(flush, 40);
    },
  };
}
