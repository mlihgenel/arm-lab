import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import type { Doctor } from "./doctor";
import type { Event } from "./events";
import type { Finding } from "./health";

const words = text.diagnostics;
const SYSTEM = "(?:dev|usr|etc|proc|sys|bin|lib|api|static|next|ws|opt\\/(?:homebrew|ros|nvidia))\\b";
const HOMES = /(?:(?:\b[A-Za-z]:)?\/Users\/|\/home\/|[A-Za-z]:\\+Users\\+)([^/\\\s"']+)(?:[/\\][^\s"',;:]*)?/g;
const SECRETS: [RegExp, string][] = [
  // In quotes a folder can have spaces in its name.
  [new RegExp(`(["'])(?:~?/(?!${SYSTEM})|[A-Za-z]:[\\\\/])[^"'\\n]*\\1`, "g"), "$1…$1"],
  [/\b(pair|token|key|secret|password|passwd|cookie|authorization)(["']?\s*[=:]\s*)(["'])(?:\\.|(?!\3)[^\\])*\3/gi, "$1$2…"],
  [/\bhf_[A-Za-z0-9]+/g, "hf_…"], [/\b(Bearer|Basic)\s+\S+/gi, "$1 …"], [/\b((?:pair|token|key|secret|password|passwd|cookie|authorization)["']?\s*[=:]\s*["']?)[^\s"'&,;]+/gi, "$1…"],
  [/(\w:\/\/)[^\s/@]+@/g, "$1…@"], [/[\w.+-]+@[\w-]+(?:\.[\w-]+)*/g, "…@…"],
  [/(\/dev\/serial\/[\w-]+\/)[^\s"',;]+/g, "$1…"], // the name of the adapter holds its serial number
  // Folders of the person; those of the system and of the agent's own addresses say nothing.
  [new RegExp(`(?<![\\w.~/:…])/(?!${SYSTEM})[^\\s"',;:/]+(?:/[^\\s"',;:/]*)+`, "g"), "/…"], [/\b[A-Za-z]:[\\/](?!\/)[^\s"',;]+/g, "…"],
  [/(?<!\bv(?:ersions?)?[\s:]*)\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)\d{1,3}(?:\.\d{1,3}){3}\b/g, "…"], [/(?<![\w:])(?!::1(?![\w:]))(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?=[0-9a-f:]*::)(?=:*[0-9a-f])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4})(?:%\w+)?(?![\w:])/gi, "…"],
  [/\b(serial(?: number| no\.?)?|s\/n)(\s*[:=#]\s*)[\w-]{4,}/gi, "$1$2…"], [/\b(serial(?: number| no\.?)?|s\/n)(\s*[:=#]?\s*)(?=[\w-]*\d)[\w-]{4,}/gi, "$1$2…"], [/(usbmodem|usbserial-?|serial=)[\w.-]+/gi, "$1…"],
];
/** Takes out what names a person or opens something. `names`: those of the computer and the account. */
export function scrub(said: string, names: string[] = []): string {
  const people = [...said.matchAll(HOMES)].map(([, name]) => name!);
  const [quoted, ...rest] = SECRETS;
  let clean = said.replace(...quoted!).replace(HOMES, (found, name: string) => (/[/\\]./.test(found.slice(found.indexOf(name) + name.length)) ? "~/…" : "~"));
  for (const [secret, instead] of rest) clean = clean.replace(secret, instead);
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
  const lines = [
    "# arm-lab report", "",
    ...(status ? [
      ...part("Versions", facts(status.versions).map((line) => line.replace(": ", " "))),
      ...part("State", [text.states[status.state] ?? status.state, ...facts({ mode: status.mode, sim: status.sim, mock: status.mock, hz: status.hz, hint: status.failure_hint, message: status.message })]),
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
  return scrub(lines.join("\n"), names).trim();
}
