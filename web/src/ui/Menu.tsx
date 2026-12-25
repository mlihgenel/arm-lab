import { ChevronDown } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import css from "./Menu.module.css";

interface Props { label: ReactNode; items: { label: string; run: () => void }[] }

/** A button that opens a short list. Nothing important is only here. */
export function Menu({ label, items }: Props) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const press = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    const key = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      opener.current?.focus();
    };
    document.addEventListener("pointerdown", press);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", press);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  return (
    <div ref={root} className={css.menu}>
      <button ref={opener} type="button" aria-expanded={open} className={css.opener} onClick={() => setOpen(!open)}>
        {label}<ChevronDown size={16} strokeWidth={1.8} aria-hidden />
      </button>
      {open && <div className={css.list}>
        {items.map((item) => <button key={item.label} type="button" onClick={() => { setOpen(false); item.run(); }}>{item.label}</button>)}
      </div>}
    </div>
  );
}
