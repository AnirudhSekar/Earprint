import { defineConfig } from "vite";
export default defineConfig({
  build: { outDir: "../src/earprint/static", emptyOutDir: true },
  plugins: [
    {
      name: "omit-duplicate-onnx-runtime",
      // Transformers.js loads this runtime from its versioned CDN.
      generateBundle(_, files) {
        for (const path of Object.keys(files))
          if (path.includes("ort-wasm-") && path.endsWith(".wasm"))
            delete files[path];
      },
    },
  ],
  server: {
    proxy: Object.fromEntries(
      ["/health", "/recognize", "/history", "/demo", "/metrics"].map((path) => [
        path,
        "http://127.0.0.1:8000",
      ]),
    ),
  },
});
