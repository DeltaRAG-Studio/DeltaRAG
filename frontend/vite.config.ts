import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

function stampServiceWorkerPlugin(): Plugin {
  let outDir = path.resolve(__dirname, "./dist");
  return {
    name: "deltarag-stamp-sw",
    apply: "build",
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      const swPath = path.join(outDir, "sw.js");
      if (!fs.existsSync(swPath)) return;
      const stamp = crypto
        .createHash("sha256")
        .update(`${Date.now()}-${Math.random()}`)
        .digest("hex")
        .slice(0, 12);
      const source = fs.readFileSync(swPath, "utf8");
      fs.writeFileSync(swPath, source.replace(/__DELTARAG_SW_VERSION__/g, stamp), "utf8");
    },
  };
}

const apiTarget = `http://127.0.0.1:${process.env.DELTARAG_PORT || "8000"}`;

export default defineConfig({
  plugins: [react(), tailwindcss(), stampServiceWorkerPlugin()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          "react-vendor": ["react", "react-dom", "react-router-dom"],
          "query-state": ["@tanstack/react-query", "zustand"],
          "ui-radix": [
            "@radix-ui/react-dialog",
            "@radix-ui/react-dropdown-menu",
            "@radix-ui/react-tabs",
            "sonner",
          ],
          icons: ["lucide-react"],
          markdown: [
            "react-markdown",
            "remark-gfm",
            "remark-math",
            "rehype-katex",
            "rehype-highlight",
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/blobs": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
});
