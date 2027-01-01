import { cpSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// PDF.js loads these on demand. Serving them ourselves keeps the viewer free of outside requests.
const pdfAssets = {
  name: "pdf-assets",
  buildStart() {
    for (const dir of ["cmaps", "standard_fonts", "wasm", "iccs"])
      cpSync(`node_modules/pdfjs-dist/${dir}`, `public/pdfjs/${dir}`, { recursive: true });
  },
};

export default defineConfig({
  plugins: [react(), pdfAssets],
  // The content security policy forbids data: scripts, so nothing is inlined.
  build: { target: "es2023", assetsInlineLimit: 0 },
  server: { proxy: { "/api": process.env.SIGNET_API ?? "http://127.0.0.1:8000" } },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}", "tests/**/*.test.{ts,tsx}"] },
});
