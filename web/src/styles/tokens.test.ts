import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";

const css = readFileSync("src/styles/tokens.css", "utf8");
type Rgb = [number, number, number, number];

function parse(value: string): Rgb {
  const hex = /^#([0-9a-f]{6})$/i.exec(value);
  if (hex) return [0, 2, 4].map((i) => parseInt(hex[1]!.slice(i, i + 2), 16)).concat(1) as Rgb;
  const rgb = /^rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\)$/.exec(value);
  if (!rgb) throw new Error(`not a colour: ${value}`);
  return rgb.slice(1).map(Number) as Rgb;
}
function token(name: string, theme: "light" | "dark"): Rgb {
  const value = new RegExp(`--${name}: ([^;]+);`).exec(css)?.[1];
  if (!value) throw new Error(`no token --${name}`);
  const pair = /^light-dark\((.+?\)?), (.+)\)$/.exec(value);
  return parse(pair ? pair[theme === "light" ? 1 : 2]! : value);
}
const over = (top: Rgb, under: Rgb): Rgb =>
  [0, 1, 2].map((i) => top[i]! * top[3] + under[i]! * (1 - top[3])).concat(1) as Rgb;
function luminance(color: Rgb) {
  const [r, g, b] = color.slice(0, 3).map((c) => c / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
function contrast(a: Rgb, b: Rgb) {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light! + 0.05) / (dark! + 0.05);
}

describe.each(["light", "dark"] as const)("%s theme", (theme) => {
  test("every text pair reaches 4.5:1", () => {
    const pairs = ["ink", "muted", "accent-text", "ok", "warn"].flatMap((text) =>
      ["bg", "surface", "raised", "inset", "side"].map((under) => [text, under]));
    pairs.push(["on-accent", "accent"], ["on-stop", "stop"], ["accent-text", "accent-soft"], ["ok", "ok-soft"]);
    const low = pairs.map(([text, under]) => [text, under, contrast(token(text!, theme), token(under!, theme))])
      .filter(([, , ratio]) => (ratio as number) < 4.5);
    expect(low).toEqual([]);
  });

  test("text on glass reaches 4.5:1 over white, black and the accent", () => {
    for (const behind of ["#ffffff", "#000000", "#ff7a2f"]) {
      const glass = over(token("glass", theme), parse(behind));
      for (const text of ["ink", "muted", "accent-text", "ok", "warn"]) {
        expect(contrast(token(text, theme), glass), `${text} over ${behind}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });
});

test("only tokens.css has raw colours, and no text is below 12 px", () => {
  const sheets = readdirSync("src", { recursive: true, encoding: "utf8" })
    .filter((name) => name.endsWith(".css") && !name.endsWith("tokens.css"));
  expect(sheets.length).toBeGreaterThan(5);
  for (const name of sheets) {
    const text = readFileSync(`src/${name}`, "utf8");
    expect(text, name).not.toMatch(/#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(/i);
    const sizes = [...text.matchAll(/font(?:-size)?:[^;]*?(\d+)px/g)].map((match) => Number(match[1]));
    for (const size of sizes) expect(size, name).toBeGreaterThanOrEqual(12);
  }
});
