import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run dev` passes everything but the panel itself to a running agent and leaves the Host
// header alone, so the agent sees one more forwarded port. For a link that pairs this browser:
//   armlab panel --port 8765 --local-port 5173 --url
const agent = process.env.ARMLAB_AGENT ?? "http://127.0.0.1:8765";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === "build" ? "/static/app/" : "/",
  build: {
    outDir: "../armlab/web/static/app",
    emptyOutDir: true,
    modulePreload: { polyfill: false },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: agent, changeOrigin: false },
      "/static": { target: agent, changeOrigin: false },
      "/ws": { target: agent, changeOrigin: false, ws: true },
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
    unstubGlobals: true,
  },
}));
