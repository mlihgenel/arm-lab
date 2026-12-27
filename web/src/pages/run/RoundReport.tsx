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
  const exam = round.by === "exam";
  const unfinished = Boolean(round.closed_at && report.left > 0);
  const areaEntries = report.areas ? Object.entries(report.areas) : [];
  return (
    <div className={css.report}>
      {exam && (
        <p className={css.hint}>
          {text.exam.auto}
          {round.final && ` · ${text.exam.finalTag}`}
          {unfinished && ` · ${text.exam.notFinished}`}
        </p>
      )}
      {exam && round.answer_ms !== null && round.answer_ms !== undefined && (
        <p className={css.quiet}>{text.exam.delay(round.answer_ms)}</p>
      )}
      {report.few && <p className={css.hint}>{words.few}</p>}
      {report.models.map((row) => (
        <section key={row.model}>
          <h3>{label(round, row.model)}</h3>
          <p>{words.row(row.worked, row.total)}</p>
          {row.total > 0 && <>
            <div className={css.range} aria-hidden><span style={{ left: `${100 * row.low}%`, right: `${100 * (1 - row.high)}%` }} /><i style={{ left: `${(100 * row.worked) / row.total}%` }} /></div>
            <p className={css.quiet}>{words.range(row.low, row.high)}</p>
            {row.median_s !== null && <p className={css.quiet}>{words.median(row.median_s)}</p>}</>}
          {WHY.some((why) => row.why[why]) && (
            <p className={css.quiet}>
              {WHY.filter((why) => row.why[why]).map((why) => words.reason(words.why[why], row.why[why]!)).join(" · ")}
              {exam && ` (${text.exam.whySource})`}
            </p>
          )}
        </section>
      ))}
      {report.fixed_start && <p className={css.quiet}>{text.exam.fixedStart}</p>}
      {!report.fixed_start && areaEntries.length > 0 && (
        <section>
          <h3>{text.exam.areasTitle}</h3>
          <dl className={css.areas}>
            {areaEntries.map(([name, counts]) => (
              <div key={name}>
                <dt>{text.exam.areaNames[name] ?? name}</dt>
                <dd>{text.exam.areaRow(counts.worked, counts.total)}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      {report.compare && <Compare round={round} compare={report.compare} few={report.few} />}
    </div>
  );
}
