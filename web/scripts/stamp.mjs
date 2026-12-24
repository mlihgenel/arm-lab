// After `vite build`: licences of the bundled packages, the digest of the source
// (tests/test_web_build.py compares it) and two checks of the result.
import { createHash } from "node:crypto";
import { readdir, readFile, writeFile } from "node:fs/promises";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const web = fileURLToPath(new URL("..", import.meta.url));
const app = join(web, "../armlab/web/static/app");
const FIRST_LOAD_KB = 350;
const sha = (data) => createHash("sha256").update(data).digest("hex");

async function files(folder) {
  const found = await readdir(join(web, folder), { recursive: true, withFileTypes: true });
  return found.filter((entry) => entry.isFile())
    .map((entry) => relative(web, join(entry.parentPath, entry.name)).split(sep).join("/"));
}

const sources = ["index.html", "package-lock.json", "vite.config.ts", ...await files("public"), ...await files("src")]
  .filter((name) => !name.includes(".test.") && !name.startsWith("src/test/") && !name.endsWith(".DS_Store"))
  .sort();
const digest = createHash("sha256");
for (const name of sources) digest.update(`${name}\0${sha(await readFile(join(web, name)))}\n`);
await writeFile(join(app, "build.json"), `${JSON.stringify({ source: digest.digest("hex") })}\n`);

let notices = "Packages compiled into this panel, with their licences.\n";
for (const name of ["react", "react-dom", "scheduler", "zustand", "lucide-react", "three"]) {
  const folder = join(web, "node_modules", name);
  const { version } = JSON.parse(await readFile(join(folder, "package.json"), "utf8"));
  notices += `\n${"=".repeat(72)}\n${name} ${version}\n\n${(await readFile(join(folder, "LICENSE"), "utf8")).trim()}\n`;
}
await writeFile(join(app, "licenses", "THIRD-PARTY.txt"), notices);

const page = await readFile(join(app, "index.html"), "utf8");
let first = 0;
for (const [, name] of page.matchAll(/(?:src|href)="\/static\/app\/([^"]+\.(?:js|css))"/g)) {
  first += gzipSync(await readFile(join(app, name))).length;
}
console.log(`first load: ${(first / 1024).toFixed(1)} KB gzip`);
if (first > FIRST_LOAD_KB * 1024) console.warn(`warning: above the ${FIRST_LOAD_KB} KB limit`);
for (const name of await readdir(join(app, "assets"))) {
  if (name.endsWith(".js") && (await readFile(join(app, "assets", name), "utf8")).includes("Component gallery")) {
    throw new Error(`the component gallery is in the production build (${name})`);
  }
}
