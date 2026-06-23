import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// During development the SPA runs on Vite (5173) and proxies API/WS calls to the
// FastAPI backend (default 127.0.0.1:8000). In production the built assets are
// served directly by FastAPI from web/dist, so these proxies are dev-only.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      "/ws": {
        target: "ws://127.0.0.1:8000",
        ws: true,
      },
    },
  },
  build: {
    outDir: "dist",
  },
});
