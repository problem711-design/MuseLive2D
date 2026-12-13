import { defineConfig } from "vite";

// Relative base so the built dist/ works from any static folder or server.
export default defineConfig({
  base: "./",
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
  preview: { host: "127.0.0.1", port: 4173 },
});