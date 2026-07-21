import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev proxy: the Python server (prod/server.py) runs on :8000 and owns the data +
// images. The React dev server proxies /api and /img to it so there is no CORS and
// no second source of truth. For a production build, serve dist/ from any static
// host and point these same paths at the Python backend (or serve dist/ from it).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      "/img": { target: "http://localhost:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
