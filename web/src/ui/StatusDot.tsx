import css from "./StatusDot.module.css";

export type Tone = "ok" | "warn" | "stop" | "off";
export function StatusDot({ tone, label }: { tone: Tone; label: string }) {
  return <span className={css.status}><span className={`${css.dot} ${css[tone]}`} aria-hidden />{label}</span>;
}
