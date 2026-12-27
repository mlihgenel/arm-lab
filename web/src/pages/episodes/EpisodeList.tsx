import { TriangleAlert } from "lucide-react";
import { useEffect, useRef } from "react";
import { EPISODE_PAGE, type EpisodeRow } from "../../api/episodes";
import { shownLabel, type EpisodeNote } from "../../state/assistant";
import { text } from "../../text/en";
import { Button } from "../../ui";
import css from "./Episodes.module.css";

const words = text.episodes;
const EDGE = 6; // px around the chosen line

interface Props {
  rows: EpisodeRow[]; offset: number; total: number; chosen: number; onChoose: (number: number) => void;
  labels?: Map<number, EpisodeNote[]>; toLookAt?: number[]; hasLabels?: boolean;
}

/** One page of the episodes. The first and the last line lead to the pages beside it. */
export function EpisodeList({ rows, offset, total, chosen, onChoose, labels, toLookAt = [], hasLabels = false }: Props) {
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const mine = current.current;
    const list = mine?.parentElement;
    if (!mine || !list) return;
    // Only the list moves: scrollIntoView() would move the page with it.
    list.scrollTop = Math.min(mine.offsetTop - EDGE, Math.max(list.scrollTop, mine.offsetTop + mine.offsetHeight + EDGE - list.clientHeight));
  }, [chosen, offset]);
  const end = offset + rows.length;
  const first = rows[0]?.index ?? 0;
  const nextFlagged = toLookAt.find((n) => n > chosen) ?? toLookAt[0];
  return (
    <div className={css.side}>
      {hasLabels && (
        <div className={css.reviewBar}>
          <span>{words.toLookAt(toLookAt.length)}</span>
          {nextFlagged !== undefined && <Button size="s" variant="quiet" onClick={() => onChoose(nextFlagged)}>{words.nextFlagged}</Button>}
        </div>
      )}
      <nav aria-label={words.list} className={css.list}>
        {offset > 0 && <button type="button" className={css.more} onClick={() => onChoose(first + 1 - EPISODE_PAGE)}>{words.earlier(offset + 1 - EPISODE_PAGE, offset)}</button>}
        {rows.map(({ index, duration_s, problems, success }) => {
          const mine = index + 1 === chosen;
          const marks = problems.map((problem) => words.short[problem]);
          const notes = labels?.get(index + 1);
          const ai = notes && shownLabel(notes);
          return (
            <button key={index} ref={mine ? current : undefined} type="button" aria-current={mine || undefined} onClick={() => onChoose(index + 1)}>
              <span className={css.line}><b>{words.title(index + 1)}</b><span>{words.seconds(duration_s)}</span></span>
              {marks.length > 0 && <span className={css.mark}><TriangleAlert size={14} strokeWidth={1.8} aria-hidden />{marks.join(", ")}</span>}
              {success !== null && <span className={css.result}>{success ? words.success : words.failure}</span>}
              {ai && <span className={ai.verdict === "completed" ? css.aiDone : css.aiFlag}>{words.aiShort[ai.verdict]}</span>}
            </button>);
        })}
        {end < total && <button type="button" className={css.more} onClick={() => onChoose(first + 1 + EPISODE_PAGE)}>{words.later(end + 1, Math.min(total, end + EPISODE_PAGE))}</button>}
      </nav>
    </div>
  );
}
