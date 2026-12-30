import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run build` writes into the agent package so FastAPI serves the viewer at /play.
// `npm run dev` serves it on :5173 and forwards API calls to the agent on :8000.
// It also bundles src/runtime.ts into runtime.js, which GameFrame inlines into a sandboxed frame.
export default defineConfig({
  base: "/play/",
  plugins: [react()],
  build: {
    outDir: "../../services/agent/src/laken_agent/static/play",
    emptyOutDir: true,
  },
  server: { proxy: { "/projects": "http://localhost:8000", "/auth": "http://localhost:8000" } },
});
