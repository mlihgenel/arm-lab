import type { LucideIcon } from "lucide-react";
import { useRef, type KeyboardEvent } from "react";
import css from "./Segmented.module.css";

interface Option<T> { value: T; label: string; icon?: LucideIcon; disabled?: boolean }
interface Props<T> { label: string; value: T; options: Option<T>[]; onChange: (value: T) => void; disabled?: boolean; title?: string }

export function Segmented<T extends string>({ label, value, options, onChange, disabled: all = false, title }: Props<T>) {
  const group = useRef<HTMLDivElement>(null);
  function move(event: KeyboardEvent) {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step || all) return;
    event.preventDefault();
    const count = options.length;
    let index = options.findIndex((option) => option.value === value);
    do index = (index + step + count) % count; while (options[index]!.disabled && options[index]!.value !== value);
    onChange(options[index]!.value);
    (group.current?.children[index] as HTMLElement).focus();
  }
  return (
    <div ref={group} role="radiogroup" aria-label={label} title={title} className={css.group} onKeyDown={move}>
      {options.map(({ value: own, label: name, icon: Icon, disabled }) => (
        <button key={own} type="button" role="radio" aria-checked={own === value} tabIndex={own === value ? 0 : -1}
          disabled={all || disabled} className={css.option} onClick={() => onChange(own)}>
          {Icon && <Icon size={16} strokeWidth={1.8} aria-hidden />}{name}
        </button>
      ))}
    </div>
  );
}
