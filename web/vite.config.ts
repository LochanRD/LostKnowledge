import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Builds into the Python package so `lk serve` works without Node installed.
// In development, run `lk serve --no-open` and `npm run dev` side by side.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/lostknowledge/web/static",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8765" },
  },
});
