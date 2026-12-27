import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const API = process.env.VITE_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Proxy in dev so the browser talks to one origin and SSE needs no CORS.
    proxy: {
      "/api": { target: API, changeOrigin: true },
      "/mcp": { target: API, changeOrigin: true },
      // The feature-flag fetch lives here; without it dev silently falls
      // back to every flag off and the UI differs from production.
      "/health": { target: API, changeOrigin: true },
    },
  },
});
