import { defineConfig } from "vite";
export default defineConfig({
  build: { outDir: "../src/earprint/static", emptyOutDir: true },
  server: {
    proxy: Object.fromEntries(
      ["/health", "/recognize", "/history", "/demo", "/metrics"].map((path) => [
        path,
        "http://127.0.0.1:8000",
      ]),
    ),
  },
});
