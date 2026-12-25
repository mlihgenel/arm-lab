import { ChevronDown } from "lucide-react";
import { useState, type ReactNode } from "react";
import css from "./Panel.module.css";

interface Props { title: string; actions?: ReactNode; tone?: "glass" | "surface"; collapsible?: boolean; closed?: boolean; children: ReactNode }

export function Panel({ title, actions, tone = "surface", collapsible = false, closed = false, children }: Props) {
  const [open, setOpen] = useState(!closed);
  return (
    <section className={`${css.panel} ${css[tone]}`}>
      <header className={css.head}>
        <h2>{collapsible
          ? <button type="button" aria-expanded={open} className={css.toggle} onClick={() => setOpen(!open)}>
              {title}<ChevronDown size={16} strokeWidth={1.8} aria-hidden /></button>
          : title}</h2>
        {actions}
      </header>
      {open && children}
    </section>
  );
}
