import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = dirname(fileURLToPath(import.meta.url));
const entry = resolve(__dirname, "viewer.ts");
const templatePath = resolve(__dirname, "template.html");
const outHtmlPath = resolve(__dirname, "..", "app.html");

const result = await build({
  entryPoints: [entry],
  bundle: true,
  minify: true,
  treeShaking: true,
  format: "esm",
  target: ["es2022"],
  write: false,
  legalComments: "none",
  metafile: true,
});

const inputs = Object.entries(result.metafile.inputs)
  .sort((a, b) => b[1].bytes - a[1].bytes)
  .slice(0, 8);
for (const [file, info] of inputs) {
  console.log(`  ${info.bytes} B  ${file}`);
}

const jsBundle = result.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
const template = readFileSync(templatePath, "utf8");
const finalHtml = template.replace("/*__BUNDLE__*/", () => jsBundle);

writeFileSync(outHtmlPath, finalHtml, "utf8");
console.log(`Built ${outHtmlPath} (${Buffer.byteLength(finalHtml, "utf8")} bytes)`);
