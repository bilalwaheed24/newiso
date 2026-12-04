import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base "./" so built assets load correctly when served by FastAPI at /
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: { outDir: "dist" },
});
