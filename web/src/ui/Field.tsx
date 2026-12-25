import { cloneElement, useId, type ReactElement } from "react";
import css from "./Field.module.css";

interface Props { label: string; hint?: string; error?: string; unit?: string; children: ReactElement<Record<string, unknown>> }

export function Field({ label, hint, error, unit, children }: Props) {
  const id = useId();
  const about = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className={css.field}>
      <label htmlFor={id}>{label}</label>
      <span className={css.input}>
        {cloneElement(children, { id, "aria-describedby": about || undefined, "aria-invalid": error ? true : undefined })}
        {unit && <span aria-hidden>{unit}</span>}
      </span>
      {hint && <span id={`${id}-hint`} className={css.hint}>{hint}</span>}
      {error && <span id={`${id}-error`} className={css.error}>{error}</span>}
    </div>
  );
}
