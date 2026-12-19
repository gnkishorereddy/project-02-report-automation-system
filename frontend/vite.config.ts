import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  base: "/app/",
  plugins: [tailwindcss()],
  server: { proxy: { "/api": { target: "http://127.0.0.1:8000" } } },
  build: { rollupOptions: { onwarn(warning, warn) {
    if (warning.code === "MODULE_LEVEL_DIRECTIVE" && warning.message.includes('"use client"')) return;
    warn(warning);
  } } },
});
