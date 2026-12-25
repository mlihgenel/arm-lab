import { Check, TriangleAlert } from "lucide-react";
import { text } from "../text/en";
import { Button } from "./Button";
import css from "./CheckList.module.css";

export interface CheckItem { key: string; ok: boolean; label: string; hint?: string; fix?: { label: string; run: () => void } }

export function CheckList({ items }: { items: CheckItem[] }) {
  return (
    <ul className={css.list}>
      {items.map(({ key, ok, label, hint, fix }) => (
        <li key={key} className={ok ? css.ok : css.missing}>
          <span className={css.mark}>{ok ? <Check size={12} strokeWidth={2.6} aria-hidden /> : <TriangleAlert size={12} strokeWidth={2.2} aria-hidden />}</span>
          <span className={css.what}>{label}{!ok && hint && <span className={css.hint}>{hint}</span>}</span>
          {!ok && fix ? <Button size="s" onClick={fix.run}>{fix.label}</Button>
            : <span className={css.state}>{ok ? text.ui.ready : text.ui.notReady}</span>}
          {!ok && fix && <span className="visually-hidden">{text.ui.notReady}</span>}
        </li>
      ))}
    </ul>
  );
}
