import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the engine runs locally; /api/engine/* is forwarded to it with the token.
const ENGINE = process.env.ENGINE_URL || "http://127.0.0.1:8070";
const TOKEN = process.env.ENGINE_TOKEN || "";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api/engine": {
        target: ENGINE,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api\/engine/, ""),
        headers: TOKEN ? { "x-engine-token": TOKEN } : {},
      },
    },
  },
  build: { chunkSizeWarningLimit: 5000 },
});
