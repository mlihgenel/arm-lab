import type { ReactNode } from "react";
import css from "./EmptyState.module.css";

export function EmptyState({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return <div className={css.empty}><h2>{title}</h2><p>{text}</p>{action}</div>;
}
