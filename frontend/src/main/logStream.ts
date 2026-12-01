import { StringDecoder } from "node:string_decoder";
import { stripVTControlCharacters } from "node:util";

/** Decode before splitting: both UTF-8 characters and color codes can span chunks. */
export function logStream(onLine: (line: string) => void) {
  const decoder = new StringDecoder("utf8");
  let pending = "";
  function emit(line: string) {
    onLine(stripVTControlCharacters(line));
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
    },
    end() {
      pending += decoder.end();
      drain();
      if (pending) emit(pending);
      pending = "";
    },
  };
}
