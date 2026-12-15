// Builds ../static/site/cairnwright.js from src/main.js: three.js (only what the scene imports) and the scene code,
// one minified browser script (IIFE, ES2020). Deterministic: the same lockfile and sources give the same bytes.
// Run: npm ci && npm run build
import { build } from "esbuild";
import { readFileSync, statSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "..", "static", "site", "cairnwright.js");
// three.js ships its whole built-in shader library (about 145 KB minified) and keeps it alive even when nothing uses it.
// This scene draws only with its own ShaderMaterial shaders, which contain no #include, so the library is cut out
// while three.module.js is read (colorspace_pars_fragment stays: every program prefix calls it). A different three.js version must be checked by hand: the markers below fail the
// build loudly rather than producing a different bundle.
const trimShaderLibrary = {
  name: "trim-three-shader-library",
  setup(b) {
    b.onLoad({ filter: /three[\\/]build[\\/]three\.module\.js$/ }, args => {
      let s = readFileSync(args.path, "utf8");
      const chunk = s.indexOf("const ShaderChunk = {");
      const chunkEnd = s.indexOf("\n};", chunk) + 3;
      const uniforms = s.indexOf("const UniformsLib = {");
      const rgb = s.indexOf("const _rgb = { r: 0, b: 0, g: 0 };");
      if (chunk < 0 || chunkEnd < 3 || uniforms < chunkEnd || rgb < uniforms) {
        throw new Error("three.module.js no longer has the layout trim-three-shader-library expects (three " + three + ")");
      }
      s = s.slice(0, chunk) + "const ShaderChunk = { colorspace_pars_fragment: colorspace_pars_fragment };" + s.slice(chunkEnd, uniforms) + "const UniformsLib = {};\nconst ShaderLib = {};\n\n" + s.slice(rgb);
      return { contents: s, loader: "js" };
    });
  },
};

const three = JSON.parse(readFileSync(join(here, "node_modules", "three", "package.json"), "utf8")).version;

await build({
  entryPoints: [join(here, "src", "main.js")],
  outfile: out,
  bundle: true,
  minify: true,
  format: "iife",
  target: "es2020",
  platform: "browser",
  treeShaking: true,
  plugins: [trimShaderLibrary],
  legalComments: "none",            // three.js's MIT notice ships in static/site/THIRD-PARTY.txt
  banner: { js: "/* Cairnwright scene. three.js r" + three.split(".")[1] + " (MIT), see THIRD-PARTY.txt */" },
  logLevel: "warning",
});

const bytes = readFileSync(out);
console.log("cairnwright.js: %d bytes, %d gzipped (three %s)", statSync(out).size, gzipSync(bytes, { level: 9 }).length, three);
