import { useId } from "react";
import css from "./Slider.module.css";

interface Props { label: string; value: number; min: number; max: number; step?: number; unit?: string; says?: string; onChange: (value: number) => void; onDone?: () => void }

/** For a value that is found by looking at what it does. `says`: the value in words. `onDone`: it was let go. */
export function Slider({ label, value, min, max, step = 1, unit = "", says = `${value}${unit}`, onChange, onDone }: Props) {
  const id = useId();
  return (
    <div className={css.slider}>
      <label htmlFor={id}>{label}</label>
      <output htmlFor={id}>{says}</output>
      <input id={id} type="range" min={min} max={max} step={step} value={value} aria-valuetext={says}
        onChange={({ target }) => onChange(Number(target.value))} onPointerUp={onDone} onBlur={onDone} />
    </div>
  );
}
