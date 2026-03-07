import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@edtech/review-components": path.resolve(__dirname, "../review-components/src/index.ts"),
    },
  },
  server: {
    port: 5174,
  },
});

