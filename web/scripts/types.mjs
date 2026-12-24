// web/schema.json (from armlab/protocol.py) -> src/api/types.gen.ts
import { writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { compileFromFile } from "json-schema-to-typescript";

const here = (path) => fileURLToPath(new URL(path, import.meta.url));
const types = await compileFromFile(here("../schema.json"), {
  additionalProperties: false,
  bannerComment: "// Made by `npm run types` from armlab/protocol.py. Do not edit.",
});
await writeFile(here("../src/api/types.gen.ts"), types);
