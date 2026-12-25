import { TriangleAlert } from "lucide-react";
import { formatBytes, formatSeconds, type DatasetSummary } from "../../state/datasets";
import { text } from "../../text/en";
import css from "./Summary.module.css";

interface Props {
  summary: DatasetSummary;
  attentionActive: boolean;
  onToggleAttention: () => void;
  activeTask: string;
  onToggleTask: (task: string) => void;
}

const SOURCE_ORDER = ["real", "sim", "mock", "unknown"] as const;
const SEG_CLASS: Record<(typeof SOURCE_ORDER)[number], string> = {
  real: css.segReal!,
  sim: css.segSim!,
  mock: css.segMock!,
  unknown: css.segUnknown!,
};

export function Summary({ summary, attentionActive, onToggleAttention, activeTask, onToggleTask }: Props) {
  const words = text.datasets.summary;
  const totalEp = summary.episodes || 0;
  const shownSources = SOURCE_ORDER.filter((key) => summary.by_source[key] > 0);
  const sizeLabel = summary.pending > 0 && summary.bytes === 0
    ? words.pending(summary.pending)
    : formatBytes(summary.bytes);

  return (
    <section className={css.card} aria-label={words.title}>
      <div className={css.top}>
        <h2 className={css.title}>{words.title}</h2>
        <p className={css.totals}>
          <span>{words.datasets(summary.datasets)}</span>
          <span className={css.sep} aria-hidden>·</span>
          <span>{words.episodes(summary.episodes)}</span>
          <span className={css.sep} aria-hidden>·</span>
          <span>{formatSeconds(summary.seconds)}</span>
          <span className={css.sep} aria-hidden>·</span>
          <span>{sizeLabel}</span>
          {summary.pending > 0 && summary.bytes > 0 && (
            <span className={css.pending}>({words.pending(summary.pending)})</span>
          )}
        </p>
      </div>

      <div className={css.row}>
        {totalEp > 0 && (
          <div className={css.bar} aria-hidden>
            {shownSources.map((key) => (
              <span
                key={key}
                className={SEG_CLASS[key]}
                style={{ width: `${(summary.by_source[key] / totalEp) * 100}%` }}
              />
            ))}
          </div>
        )}
        <div className={css.legend}>
          {shownSources.map((key) => (
            <span key={key} className={css.item}>
              <span className={`${css.swatch} ${SEG_CLASS[key]}`} aria-hidden />
              <span>{words.sources[key]}</span>
              <strong>{summary.by_source[key]}</strong>
            </span>
          ))}
        </div>
        {summary.attention.length > 0 && (
          <button
            type="button"
            className={css.attentionBtn}
            aria-pressed={attentionActive}
            onClick={onToggleAttention}
          >
            <TriangleAlert size={14} strokeWidth={2} aria-hidden />
            {words.needLook(summary.attention.length)}
          </button>
        )}
      </div>

      {summary.tasks.length > 0 && (
        <div className={css.tasks} role="group" aria-label={words.tasksLabel}>
          {summary.tasks.map((task) => {
            const active = activeTask === task.text;
            return (
              <button
                key={task.text}
                type="button"
                className={css.taskTag}
                aria-pressed={active}
                onClick={() => onToggleTask(active ? "" : task.text)}
              >
                <span>{task.text}</span>
                <span className={css.taskCount}>{task.episodes}</span>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
