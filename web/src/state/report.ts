import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import type { Doctor } from "./doctor";
import type { Event } from "./events";
import type { Finding } from "./health";
import { stateName } from "./stateName";

const words = text.diagnostics;
const SYSTEM = "(?:dev|usr|etc|proc|sys|bin|lib|api|static|next|ws|opt\\/(?:homebrew|ros|nvidia))\\b";
const HOMES = /(?:(?:\b[A-Za-z]:)?\/Users\/|\/home\/|[A-Za-z]:\\+Users\\+)([^/\\\s"']+)(?:[/\\][^\s"',;:]*)?/g;
const SECRET_KEY = "(?<![A-Za-z0-9_-])((?:[A-Za-z0-9_-]*[_-])?(?:pair|token|key|secret|password|passwd|cookie|authorization))";
/** `access_token` in any case, and `accessToken`, where only the capital letter shows where the word begins. */
const KEYS: [string, string][] = [
  [SECRET_KEY, "gi"],
  ["(?<![A-Za-z0-9_-])([A-Za-z0-9]+(?:Token|Key|Secret|Password|Passwd|Cookie|Authorization))", "g"],
];
const GAP = "\\s{0,8}"; // bounded: a long empty stretch would be searched again from each of its places
// A value may go over some lines, but not into the next part of the report. A quote before a word opens another value.
const QUOTED_END = "(?!\\w)", NEXT_LINE = "\\n(?!## |- )";
const QUOTED_PATHS: [RegExp, string][] = [
  // In quotes a folder can have spaces, UNC prefixes, or the other quote mark.
  [new RegExp(`"(?:~?/(?!${SYSTEM})|[A-Za-z]:[\\\\/]|\\\\\\\\[^\\\\"\\n]+\\\\)[^"\\n]*"`, "g"), '"…"'],
  [new RegExp(`'(?:~?/(?!${SYSTEM})|[A-Za-z]:[\\\\/]|\\\\\\\\[^\\\\'\\n]+\\\\)[^'\\n]*'`, "g"), "'…'"],
];
const SECRETS: [RegExp, string][] = [
  // Whole Cookie / Set-Cookie header line (may contain commas, spaces, or quoted values).
  [/(?<![A-Za-z0-9_-])((?:set-)?cookie[ \t]*[:=][ \t]*)(?!…)[^\r\n]+/gi, "$1…"],
  ...KEYS.flatMap(([key, flags]): [RegExp, string][] => [
    [new RegExp(`${key}(["']?${GAP}[=:]${GAP})"(?:\\\\[^]|[^"\\\\\\n]|${NEXT_LINE})*"${QUOTED_END}`, flags), "$1$2…"],
    [new RegExp(`${key}(["']?${GAP}[=:]${GAP})'(?:\\\\[^]|[^'\\\\\\n]|${NEXT_LINE})*'${QUOTED_END}`, flags), "$1$2…"],
    // No end of it is found: the rest of the line goes.
    [new RegExp(`${key}(["']?${GAP}[=:]${GAP})["'][^\\n]+`, flags), "$1$2…"],
  ]),
  [/\bhf_[A-Za-z0-9]+/g, "hf_…"],
  [/\b(Bearer|Basic)[ \t]+\S+/gi, "$1 …"],
  ...KEYS.map(([key, flags]): [RegExp, string] => [new RegExp(`${key}(["']?${GAP}[=:]${GAP}["']?)[^\\s"'&,;]+`, flags), "$1$2…"]),
  [/(\w:\/\/)[^\s/@]+@/g, "$1…@"],
  [/(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*/g, "…@…"],
  [/(\/dev\/serial\/[\w-]+\/)[^\s"',;]+/g, "$1…"], // the name of the adapter holds its serial number
  // Folders of the person; those of the system and of the agent's own addresses say nothing.
  [/(?<![\w.~/:…])~\/(?!…)[^\s"',;]+/g, "~/…"],
  [new RegExp(`(?<![\\w.~/:…])/(?!${SYSTEM})[^\\s"',;:/]+(?:/[^\\s"',;:/]*)+`, "g"), "/…"],
  [/\b[A-Za-z]:[\\/](?!\/)[^\s"',;]+/g, "…"],
  [/(?<![A-Za-z0-9\\])\\\\[^\s"',;\\]+\\[^\s"',;]+/g, "…"],
  [/(?<!\bv(?:ersions?)?[ \t:]{0,4})\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)\d{1,3}(?:\.\d{1,3}){3}\b/g, "…"],
  [/(?<![\w:])(?!::1(?![\w:]))(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?=[0-9a-f:]*::)(?=:*[0-9a-f])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4})(?:%\w+)?(?![\w:])/gi, "…"],
  [/\b(serial(?: number| no\.?)?|s\/n)([ \t]{0,8}[:=#][ \t]{0,8})[\w-]{4,}/gi, "$1$2…"],
  [/\b(serial(?: number| no\.?)?|s\/n)([ \t]{0,8}[:=#]?[ \t]{0,8})(?=[\w-]*\d)[\w-]{4,}/gi, "$1$2…"],
  [/(usbmodem|usbserial-?|serial=)[\w.-]+/gi, "$1…"],
];
/** Takes out what names a person or opens something. `names`: those of the computer and the account. */
export function scrub(said: string, names: string[] = []): string {
  const people = [...said.matchAll(HOMES)].map(([, name]) => name!);
  let clean = said;
  for (const [pattern, instead] of QUOTED_PATHS) clean = clean.replace(pattern, instead);
  clean = clean.replace(HOMES, (found, name: string) => (/[/\\]./.test(found.slice(found.indexOf(name) + name.length)) ? "~/…" : "~"));
  for (const [secret, instead] of SECRETS) clean = clean.replace(secret, instead);
  for (const name of [...new Set([...names, ...people])].filter((one) => one.length > 1).sort((a, b) => b.length - a.length)) {
    const plain = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    clean = clean.replace(new RegExp(`(?<![A-Za-z0-9])${plain}(?![A-Za-z0-9])`, "gi"), "…");
  }
  return clean;
}

const facts = (values: Record<string, unknown> = {}) => Object.entries(values).filter(([, value]) => value !== null && value !== undefined).map(([key, value]) => `${key}: ${String(value)}`);
const part = (title: string, lines: string[]) => (lines.length ? [`## ${title}`, ...lines, ""] : []);
const clock = (at: Date) => at.toTimeString().slice(0, 8);

/** What a helper asks for, as text: versions, state, what is wrong, measurements and the last events. */
export function report({ status, found, doctor, events, names }: { status: PanelStatus | null; found: Finding[]; doctor: Doctor | null; events: Event[]; names: string[] }): string {
  const bad = doctor?.checks.filter((check) => check.status !== "ok") ?? [];
  const versions = status
    ? part(
        "Versions",
        Object.entries(status.versions ?? {})
          .filter(([, value]) => value !== null && value !== undefined)
          .map(([key, value]) => {
            const text = String(value);
            return /^\d+(?:\.\d+){1,3}$/.test(text) ? `${key} ${text}` : scrub(`${key} ${text}`, names);
          }),
      )
    : [];
  const body = [
    ...(status ? [
      ...part("State", [stateName(status), ...facts({ mode: status.mode, sim: status.sim, mock: status.mock, hz: status.hz, hint: status.failure_hint, message: status.message })]),
    ] : [words.report.noStatus, ""]),
    ...part("Findings", found.map(({ tone, text: said }) => `- [${tone}] ${said}`)),
    ...(status ? [
      ...part("Arms", Object.keys(status.voltage_v).map((arm) => `- ${arm}: ${facts({ volts: status.voltage_v[arm], ...status.temp_c[arm], calibration_matches: status.calibration[arm]?.match }).join(", ")}`)),
      ...part("Cameras", Object.entries(status.cameras).map(([name, { ready, age_ms, problem }]) => `- ${name}: ${facts({ ready, age_ms, problem }).join(", ")}`)),
      ...part("Measurements", [...facts(status.metrics), ...facts({ ...status.host })]),
    ] : []),
    ...part("Installation checks", bad.map(({ status: how, name, detail, fix }) => `- [${how}] ${[name, detail, fix].filter(Boolean).join(" · ")}`)),
    ...part("Last events", events.slice(0, 40).map(({ at, text: said, error, count }) => `- ${clock(at)}${error ? " !" : ""} ${said}${count > 1 ? ` ${words.log.times(count)}` : ""}`)),
  ];
  return ["# arm-lab report", "", ...versions, scrub(body.join("\n"), names)].join("\n").trim();
}
