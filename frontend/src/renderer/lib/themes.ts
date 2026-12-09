import type { ThemeName } from "./types";

export type ThemeDefinition = {
  name: ThemeName;
  label: string;
  mode: "light" | "dark";
  /** Swatch preview: the single accent, its tonal tint, and the neutral canvas. */
  colors: [string, string, string];
};

export const themes: ThemeDefinition[] = [
  { name: "paper", label: "Paper", mode: "light", colors: ["#376a63", "#dfe7e3", "#fbfaf8"] },
  { name: "sage", label: "Sage", mode: "light", colors: ["#4f6753", "#e2e7df", "#fbfaf8"] },
  { name: "sky", label: "Sky", mode: "light", colors: ["#35647a", "#dfe6ea", "#fbfaf8"] },
  { name: "rose", label: "Rose", mode: "light", colors: ["#85515d", "#ece2e2", "#fbfaf8"] },
  { name: "graphite", label: "Graphite", mode: "dark", colors: ["#68a89c", "#22302e", "#16191d"] },
  { name: "forest", label: "Forest", mode: "dark", colors: ["#80ad83", "#263028", "#16191d"] },
  { name: "midnight", label: "Midnight", mode: "dark", colors: ["#75a9c1", "#222d33", "#16191d"] },
  { name: "plum", label: "Plum", mode: "dark", colors: ["#b28aa8", "#2e2830", "#16191d"] }
];
