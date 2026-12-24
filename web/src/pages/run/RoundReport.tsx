import { label, WHY, type Report, type Round } from "../../state/rounds";
import { text } from "../../text/en";
import css from "./Round.module.css";

const words = text.round;

function Compare({ round, compare, few }: { round: Round; compare: NonNullable<Report["compare"]>; few: boolean }) {
  const { better, worse, same, other_place, p } = compare;
  if (!better.length && !worse.length && !same && !other_place) return null;
  const value = p < 0.001 ? "p < 0.001" : `p = ${p.toFixed(3)}`;
  const sentence = !better.length && !worse.length ? (same ? words.same : "")
    : `${words.differ(label(round, round.models[1]!), better.length, worse.length)}${few ? "" : ` ${p < 0.05 ? words.sure(value) : words.unsure(value)}`}`;
  return <>{sentence && <p>{sentence}</p>}{other_place > 0 && <p className={css.quiet}>{words.left_out(other_place)}</p>}</>;
}

/** What the results say, and how much that is worth. */
export function RoundReport({ round, report }: { round: Round; report: Report }) {
  return (
    <div className={css.report}>
      {report.few && <p className={css.hint}>{words.few}</p>}
      {report.models.map((row) => (
        <section key={row.model}>
          <h3>{label(round, row.model)}</h3>
          <p>{words.row(row.worked, row.total)}</p>
          {row.total > 0 && <>
            <div className={css.range} aria-hidden><span style={{ left: `${100 * row.low}%`, right: `${100 * (1 - row.high)}%` }} /><i style={{ left: `${(100 * row.worked) / row.total}%` }} /></div>
            <p className={css.quiet}>{words.range(row.low, row.high)}</p>
            {row.median_s !== null && <p className={css.quiet}>{words.median(row.median_s)}</p>}</>}
          {WHY.some((why) => row.why[why]) && <p className={css.quiet}>{WHY.filter((why) => row.why[why]).map((why) => words.reason(words.why[why], row.why[why]!)).join(" · ")}</p>}
        </section>
      ))}
      {report.compare && <Compare round={round} compare={report.compare} few={report.few} />}
    </div>
  );
}
