import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";

// One self-contained index.html (JS + CSS inlined): works offline inside the .exe,
// no web server or file:// module/CORS issues.
export default defineConfig({
  plugins: [react(), viteSingleFile()],
  base: "./",
  build: { outDir: "../dist", emptyOutDir: true },
});
