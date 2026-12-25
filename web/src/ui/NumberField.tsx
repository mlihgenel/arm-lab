import { useState } from "react";
import { text } from "../text/en";
import { Field } from "./Field";

interface Props { label: string; value: number | null; min: number; max: number; step?: number; whole?: boolean; unit?: string; hint?: string; disabled?: boolean; onChange: (value: number | null) => void }

/** A value out of range is not corrected in silence: `onChange(null)` and the reason. */
export function NumberField({ label, value, min, max, step = 1, whole = false, unit, hint, disabled, onChange }: Props) {
  const [typed, setTyped] = useState<string | null>(null); // what is wrong as it was typed
  const shown = typed ?? (value === null ? "" : String(value));
  const parse = (raw: string) => {
    const number = raw.trim() === "" ? NaN : Number(raw);
    return number >= min && number <= max && (!whole || Number.isInteger(number)) ? number : null;
  };
  return (
    <Field label={label} hint={hint} unit={unit} error={parse(shown) === null ? text.ui.range(min, max) : undefined}>
      <input type="text" inputMode={Number.isInteger(step) ? "numeric" : "decimal"} value={shown} disabled={disabled}
        onChange={({ target }) => {
          const number = parse(target.value);
          setTyped(target.value);
          onChange(number);
        }} onBlur={() => { if (parse(shown) !== null) setTyped(null); }} />
    </Field>
  );
}
