import { X } from "lucide-react";
import { useEffect, useRef } from "react";
import { text as words } from "../text/en";
import css from "./Toast.module.css";

const SHOWN_MS = 5000;
interface Props { tone: "ok" | "stop"; text: string; sticky?: boolean; onDismiss: () => void }

export function Toast({ tone, text, sticky = false, onDismiss }: Props) {
  const dismiss = useRef(onDismiss);
  useEffect(() => { dismiss.current = onDismiss; });
  useEffect(() => {
    if (sticky) return;
    const timer = setTimeout(() => dismiss.current(), SHOWN_MS);
    return () => clearTimeout(timer);
  }, [sticky, text]);
  return (
    <div role={tone === "stop" ? "alert" : "status"} className={`${css.toast} ${css[tone]}`}>
      <span>{text}</span>
      <button type="button" aria-label={words.ui.dismiss} onClick={onDismiss}><X size={16} strokeWidth={1.8} aria-hidden /></button>
    </div>
  );
}
