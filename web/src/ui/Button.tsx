import type { LucideIcon } from "lucide-react";
import { useId, type ButtonHTMLAttributes } from "react";
import css from "./Button.module.css";

interface Props extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "disabled"> {
  variant?: "primary" | "default" | "quiet" | "danger";
  size?: "l" | "m" | "s";
  icon?: LucideIcon;
  busy?: boolean;
  why?: string; // why it cannot be pressed now
}
export function Button({ variant = "default", size = "m", icon: Icon, busy = false, why, children, className = "", ...rest }: Props) {
  const id = useId();
  const button = (
    <button type="button" {...rest} disabled={busy || Boolean(why)} aria-busy={busy || undefined}
      aria-describedby={why ? id : rest["aria-describedby"]}
      className={`${css.button} ${css[variant]} ${css[size]} ${className}`}>
      {Icon && <Icon size={16} strokeWidth={1.8} aria-hidden />}{children}
    </button>
  );
  return why ? <span className={css.with}>{button}<span id={id} className={css.why}>{why}</span></span> : button;
}
