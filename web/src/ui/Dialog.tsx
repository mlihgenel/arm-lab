import { X } from "lucide-react";
import { createContext, use, useEffect, useId, useRef, type ReactNode } from "react";
import { text } from "../text/en";
import { Button } from "./Button";
import css from "./Dialog.module.css";

/** A modal covers the page, so each one carries its own emergency stop. The app provides it. */
export const DialogSafety = createContext<ReactNode>(null);

interface Props { title: string; onClose: () => void; actions?: ReactNode; children: ReactNode }

export function Dialog({ title, onClose, actions, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const safety = use(DialogSafety);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const element = dialog.current!;
    element.showModal();
    return () => {
      element.close();
      opener?.focus();
    };
  }, []);
  return (
    <dialog ref={dialog} aria-labelledby={id} className={css.dialog}
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <header className={css.head}>
        <h2 id={id}>{title}</h2>
        {safety}
        <Button variant="quiet" icon={X} aria-label={text.ui.close} onClick={onClose} className={css.close} />
      </header>
      <div className={css.body}>{children}</div>
      {actions && <footer className={css.actions}>{actions}</footer>}
    </dialog>
  );
}
