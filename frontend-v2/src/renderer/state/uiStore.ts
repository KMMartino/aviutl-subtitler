import { createStore } from "./createStore";

export type Workspace = "subtitles" | "autoedit" | "moments" | "library" | "settings";
export type SettingsSectionId = "providers" | "shortvideo" | "tools" | "appearance" | "about";
export type ToastTone = "ok" | "warn" | "danger" | "info";
export type Toast = { id: number; tone: ToastTone; message: string };

type UiState = {
  workspace: Workspace;
  settingsSection: SettingsSectionId;
  navPinned: boolean;
  drawerOpen: boolean;
  wizardOpen: boolean;
  toasts: Toast[];
};

const PIN_KEY = "subutl.v2.navPinned";
export const SETUP_DISMISSED_KEY = "subutl.v2.setupDismissed";

export function readFlag(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

export function writeFlag(key: string, value: boolean): void {
  try {
    window.localStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* storage unavailable: preference simply isn't persisted */
  }
}

export const uiStore = createStore<UiState>({
  workspace: "autoedit",
  settingsSection: "providers",
  navPinned: typeof window === "undefined" ? false : readFlag(PIN_KEY),
  drawerOpen: false,
  wizardOpen: false,
  toasts: [],
});

let toastId = 0;

export const ui = {
  navigate(workspace: Workspace) {
    uiStore.set({ workspace });
  },
  openSettings(section: SettingsSectionId = "providers") {
    uiStore.set({ workspace: "settings", settingsSection: section });
  },
  setSettingsSection(settingsSection: SettingsSectionId) {
    uiStore.set({ settingsSection });
  },
  togglePinned() {
    const navPinned = !uiStore.get().navPinned;
    writeFlag(PIN_KEY, navPinned);
    uiStore.set({ navPinned });
  },
  setDrawer(drawerOpen: boolean) {
    uiStore.set({ drawerOpen });
  },
  openWizard() {
    uiStore.set({ wizardOpen: true });
  },
  closeWizard() {
    writeFlag(SETUP_DISMISSED_KEY, true);
    uiStore.set({ wizardOpen: false });
  },
  toast(message: string, tone: ToastTone = "info", timeoutMs = 5000) {
    const id = ++toastId;
    uiStore.set((state) => ({ toasts: [...state.toasts, { id, tone, message }] }));
    if (timeoutMs > 0) setTimeout(() => ui.dismissToast(id), timeoutMs);
  },
  dismissToast(id: number) {
    uiStore.set((state) => ({ toasts: state.toasts.filter((toast) => toast.id !== id) }));
  },
};
