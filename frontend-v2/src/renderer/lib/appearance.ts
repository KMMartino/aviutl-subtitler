import type { ThemeName } from "@canon/renderer/lib/types";

export type ThemeMode = "dark" | "light";
export type AccentHue = "teal" | "indigo" | "rose";
export type Appearance = { mode: ThemeMode; accent: AccentHue };

export const accentHues: AccentHue[] = ["teal", "indigo", "rose"];

const legacyToAppearance: Record<ThemeName, Appearance> = {
  graphite: { mode: "dark", accent: "teal" },
  forest: { mode: "dark", accent: "teal" },
  midnight: { mode: "dark", accent: "indigo" },
  plum: { mode: "dark", accent: "rose" },
  paper: { mode: "light", accent: "teal" },
  sage: { mode: "light", accent: "teal" },
  sky: { mode: "light", accent: "indigo" },
  rose: { mode: "light", accent: "rose" },
};

const appearanceToLegacy: Record<ThemeMode, Record<AccentHue, ThemeName>> = {
  dark: { teal: "graphite", indigo: "midnight", rose: "plum" },
  light: { teal: "paper", indigo: "sky", rose: "rose" },
};

/** Studio Dark is the default for unknown or missing legacy values. */
export function appearanceFromTheme(theme: ThemeName | undefined): Appearance {
  return (theme && legacyToAppearance[theme]) || { mode: "dark", accent: "teal" };
}

/** Persists appearance through the existing AppSettings.theme field (no schema change). */
export function themeFromAppearance({ mode, accent }: Appearance): ThemeName {
  return appearanceToLegacy[mode][accent];
}

export const accentSwatch: Record<AccentHue, string> = { teal: "#68a89c", indigo: "#8f98ea", rose: "#dc8da0" };

export function applyAppearance(appearance: Appearance, root: HTMLElement = document.documentElement): void {
  root.dataset.theme = appearance.mode;
  root.dataset.accent = appearance.accent;
}
