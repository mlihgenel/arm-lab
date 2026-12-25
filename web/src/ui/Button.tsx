import type { LucideIcon } from "lucide-react";
import { useId, type ButtonHTMLAttributes } from "react";
import css from "./Button.module.css";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "default" | "quiet" | "danger";
  size?: "l" | "m" | "s";
  icon?: LucideIcon;
  busy?: boolean;
  why?: string; // why it cannot be pressed now
  tucked?: boolean; // `why` only as a tooltip and for screen readers
}
export function Button({ variant = "default", size = "m", icon: Icon, busy = false, why, disabled = false, tucked = false, children, className = "", ...rest }: Props) {
  const id = useId();
  const button = (
    <button type="button" {...rest} disabled={disabled || busy || Boolean(why)} aria-busy={busy || undefined} title={tucked && why ? why : rest.title}
      aria-describedby={why ? id : rest["aria-describedby"]}
      className={`${css.button} ${css[variant]} ${css[size]} ${className}`}>
      {Icon && <Icon size={16} strokeWidth={1.8} aria-hidden />}{children}
    </button>
  );
  return why ? <span className={css.with}>{button}<span id={id} className={tucked ? "visually-hidden" : css.why}>{why}</span></span> : button;
}
