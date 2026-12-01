import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const root = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  resolve: {
    alias: { "@canon": path.join(root, ".staged", "src") },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    exclude: ["dist/**", "dist-electron/**", "node_modules/**", ".staged/**"],
  },
});
