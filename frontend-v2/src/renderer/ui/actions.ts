import { errorMessage } from "../lib/format";
import { ui } from "../state/uiStore";

export async function invoke(action: () => Promise<unknown>): Promise<void> {
  try {
    await action();
  } catch (error) {
    ui.toast(errorMessage(error), "danger");
  }
}

export async function copyText(
  text: string,
  confirmation: string,
): Promise<void> {
  await invoke(async () => {
    await navigator.clipboard.writeText(text);
    ui.toast(confirmation, "ok");
  });
}

export async function openPath(path: string): Promise<void> {
  await invoke(async () => {
    const message = await window.subtitler.openPath(path);
    if (message) throw new Error(message);
  });
}
