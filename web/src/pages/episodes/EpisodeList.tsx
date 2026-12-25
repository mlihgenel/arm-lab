import { TriangleAlert } from "lucide-react";
import { useEffect, useRef } from "react";
import type { EpisodeRow } from "../../api/episodes";
import { text } from "../../text/en";
import css from "./Episodes.module.css";

const words = text.episodes;

export function EpisodeList({ rows, chosen, onChoose }: { rows: EpisodeRow[]; chosen: number; onChoose: (number: number) => void }) {
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => { current.current?.scrollIntoView?.({ block: "nearest" }); }, [chosen, rows.length]);
  return (
    <nav aria-label={words.list} className={css.list}>
      {rows.map(({ index, duration_s, problems, success }) => {
        const mine = index + 1 === chosen;
        const marks = problems.map((problem) => words.short[problem]);
        return (
          <button key={index} ref={mine ? current : undefined} type="button" aria-current={mine || undefined} onClick={() => onChoose(index + 1)}>
            <span className={css.line}><b>{words.title(index + 1)}</b><span>{words.seconds(duration_s)}</span></span>
            {marks.length > 0 && <span className={css.mark}><TriangleAlert size={14} strokeWidth={1.8} aria-hidden />{marks.join(", ")}</span>}
            {success !== null && <span className={css.result}>{success ? words.success : words.failure}</span>}
          </button>);
      })}
    </nav>
  );
}
