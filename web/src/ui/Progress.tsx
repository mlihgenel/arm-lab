import css from "./Progress.module.css";

/** `value` from 0 to 1; null: how much is left is not known. */
export function Progress({ value, label }: { value: number | null; label: string }) {
  const percent = value === null ? undefined : Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div className={css.progress}>
      <span aria-hidden>{label}{percent !== undefined && <span className={css.value}>{percent} %</span>}</span>
      <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className={css.track}>
        <span className={percent === undefined ? css.moving : css.fill} style={percent === undefined ? undefined : { width: `${percent}%` }} />
      </div>
    </div>
  );
}
