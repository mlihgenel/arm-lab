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
  const showCompare = Boolean(report.compare && !(exam && report.left > 0));
  const areaModels = report.areas ? round.models.filter((mid) => report.areas?.[mid]) : [];
  const areaNames = areaModels.length ? Object.keys(report.areas![areaModels[0]!]!) : [];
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
      {report.models.map((row) => {
        const seen = exam && round.training_exam_seeds && row.model in round.training_exam_seeds
          ? round.training_exam_seeds[row.model]
          : undefined;
        return (
          <section key={row.model}>
            <h3>{label(round, row.model)}</h3>
            <p>{words.row(row.worked, row.total)}</p>
            {row.total > 0 && <>
              <div className={css.range} aria-hidden><span style={{ left: `${100 * row.low}%`, right: `${100 * (1 - row.high)}%` }} /><i style={{ left: `${(100 * row.worked) / row.total}%` }} /></div>
              <p className={css.quiet}>{words.range(row.low, row.high)}</p>
              {!exam && row.median_s !== null && <p className={css.quiet}>{words.median(row.median_s)}</p>}</>}
            {WHY.some((why) => row.why[why]) && (
              <p className={css.quiet}>
                {WHY.filter((why) => row.why[why]).map((why) => words.reason(words.why[why], row.why[why]!)).join(" · ")}
                {exam && ` (${text.exam.whySource})`}
              </p>
            )}
            {exam && row.unseen && <p className={css.quiet}>{text.exam.unseen(row.unseen.worked, row.unseen.total, row.total)}</p>}
            {seen === null && <p className={css.quiet}>{text.exam.trainingUnchecked}</p>}
            {typeof seen === "number" && seen > 0 && <p className={css.quiet}>{text.exam.trainingOverlap(seen)}</p>}
          </section>
        );
      })}
      {report.fixed_start && <p className={css.quiet}>{text.exam.fixedStart}</p>}
      {!report.fixed_start && areaNames.length > 0 && (
        <section>
          <h3>{text.exam.areasTitle}</h3>
          <table className={css.areaTable}>
            <thead>
              <tr>
                <th>{text.exam.areaColumn}</th>
                {areaModels.map((mid) => <th key={mid}>{label(round, mid)}</th>)}
              </tr>
            </thead>
            <tbody>
              {areaNames.map((name) => (
                <tr key={name}>
                  <th>{text.exam.areaNames[name] ?? name}</th>
                  {areaModels.map((mid) => {
                    const counts = report.areas![mid]![name];
                    return <td key={mid}>{counts ? text.exam.areaRow(counts.worked, counts.total) : "–"}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {showCompare && report.compare && <Compare round={round} compare={report.compare} few={report.few} />}
    </div>
  );
}
