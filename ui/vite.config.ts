import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const board = "http://127.0.0.1:7317";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, assetsInlineLimit: 0 },
  server: {
    proxy: {
      "/api": {
        target: board,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (request) => request.setHeader("Origin", board));
        },
      },
    },
  },
});
